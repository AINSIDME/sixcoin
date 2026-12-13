# Resultados de prueba — evidencia real, no estimada

Entorno de ejecución: Windows 11, Python 3.12.6, entorno virtual aislado en
`.venv/` con dependencias fijadas por hash (`requirements.txt`,
`requirements-dev.txt`). Ejecutado 2026-12-13.

## 1. Suite de pruebas automatizadas (pytest)

```
$ .venv\Scripts\python.exe -m pytest tests/ -v
...
40 passed in 3.79s
```

Las 40 pruebas y qué verifica cada grupo:

| Archivo | Pruebas | Qué demuestra |
|---|---:|---|
| `test_crypto.py` | 7 | Direcciones, firmas ECDSA (válidas/inválidas/manipuladas), firma/verificación ML-DSA-44 |
| `test_transaction.py` | 7 | El sighash liga red+entradas+salidas; multisig m-de-n; rechazo de entradas duplicadas, salidas negativas, exceso de gasto |
| `test_consensus.py` | 7 | Firma inválida, doble gasto intra-bloque, coinbase excesivo, PoW inválido, txid duplicado (CVE-2012-2459), madurez de coinbase, **reorganización de cadena preservando saldos** |
| `test_emission.py` | 4 | Límite exacto de emisión (altura de producción 6,930,000), el mismo límite minado de verdad a escala reducida, recompensa excesiva rechazada, suministro total correcto tras una reorganización |
| `test_wallet_security.py` | 4 | El flujo de firma en dos fases firma exactamente lo mostrado; manipular destino o monto después de firmar invalida la firma; fondos insuficientes rechazados |
| `test_hybrid_pq.py` | 5 | Transacciones clásicas aceptadas hoy; rechazadas si se activa la política híbrida; firma ML-DSA válida aceptada; firma ML-DSA manipulada rechazada |
| `test_dos_resilience.py` | 4 | Límite de tasa por par, mensaje sobredimensionado desconecta sin tumbar el nodo, límite de conexiones entrantes |
| `test_release_integrity.py` | 2 | Un árbol de archivos sin modificar verifica OK; un solo byte modificado se detecta |

## 2. Un error real encontrado y corregido durante esta sesión

Al bajar la dificultad de minería para que las pruebas corrieran en
segundos en vez de minutos, aparecieron dos fallos reales (no de las
pruebas, del código de consenso/red):

1. **Reglas de timestamp demasiado estrictas** (`chainstate.py`): exigía
   `timestamp > timestamp_del_padre` estrictamente. Con minería rápida,
   varios bloques caen dentro del mismo segundo de reloj y la regla los
   rechazaba a todos como "timestamp-too-old". Se corrigió a `timestamp <
   timestamp_del_padre` (rechaza solo que el tiempo retroceda, no que se
   mantenga). Esta es la misma flexibilidad que Bitcoin da con su regla real
   (mediana de los últimos 11 bloques, no "mayor que el padre inmediato").
2. **Interbloqueo real en `p2p.py::P2PNode.stop()`**: mantenía el lock de
   pares mientras llamaba a `peer.close()`, que a su vez intenta adquirir
   el mismo lock (no reentrante) para eliminarse de la lista — interbloqueo
   garantizado. Las pruebas de `test_dos_resilience.py` lo expusieron de
   inmediato: cada prueba colgaba indefinidamente en su `finally:
   node.stop()`. Corregido tomando una copia de la lista de pares *antes*
   de soltar el lock, y cerrando cada par sin mantenerlo.

Ambos quedan documentados también en `docs/THREAT_MODEL.md` como el tipo de
hallazgo que una auditoría externa debería buscar — se arreglaron porque
las pruebas los encontraron, no porque se previeron de antemano.

También se corrigió un error de diseño anterior a escribir las pruebas (no
detectado por un fallo de test, sino por inspección antes de confiar en el
mecanismo): la primera versión de `accept_block`/`reorganize_to` no
revalidaba las transacciones de una rama lateral contra el estado UTXO
correcto de esa rama antes de aceptarla, y no tenía forma de deshacer una
reconexión fallida a mitad de camino. Se rediseñó como una repetición
("replay") completa desde el punto de bifurcación sobre una copia del UTXO
set, confirmada solo si gana por trabajo acumulado, revertida por completo
si falla o no gana. Ver el comentario extenso en `chainstate.py::accept_block`.

## 3. Rendimiento de minería (banco de pruebas real, no estimado)

```
difficulty_bits=20  blocks=8  total_time=84.77s  avg_time_per_block=10.596s
implied hashrate ~ 98,958 "hashes"/sec (incluye el costo de serializar a
JSON en cada intento de nonce -- ver sixcoin/miner.py, no optimizado)
```

Esto llevó a bajar `params.INITIAL_DIFFICULTY_BITS` de 20 a 16
(2^16 = 65,536 intentos promedio ≈ 0.66 s/bloque), para que la demo
interactiva de varios bloques y una reorganización sea practicable. Un nodo
en C++ con `libsecp256k1`/minería en C haría muchísimos más hashes/seg;
esta cifra mide el prototipo en Python, no una comparación de hashrate con
Bitcoin real.

## 4. Tamaños de firma poscuántica medidos (FIPS 204 / FIPS 205)

```
ML-DSA-44            pk=1312B  sk=2560B  sig=2420B  sign=4.99ms  verify=0.00ms
SLH-DSA-SHAKE-128s    pk=32B   sk=64B   sig=7856B  keygen=94.55ms  sign=689.34ms  verify=1.00ms
```

Coincide con los tamaños oficiales de los estándares FIPS 204/205
(confirmando que `pqcrypto` implementa las especificaciones finales, no un
borrador). SLH-DSA tiene firmas ~3.2x más grandes y firmar es ~140x más
lento que ML-DSA en esta medición -- consistente con ser el respaldo
"hash-based" más conservador, no la opción primaria.

## 5. Demo de red local de 3 nodos (procesos separados, TCP real)

```
$ .venv\Scripts\python.exe scripts\demo_three_nodes.py

=== 1. Wallets and genesis ===
alice (miner) address: SjrCLgSgPw1H6Xp26y2Tm7wmS3ArDMM24f
bob address:            SdqUK8CkHcmTxteWG1WNojfCR597WKJ24v
genesis hash: 9da601dfb4343bf315daf6c3a31e14f5d8cdb8aec71549a177bbb732bd810b89

=== 2. Launching 3 node processes (real TCP, loopback) ===
node1 RPC reachable at http://127.0.0.1:19301
node2 RPC reachable at http://127.0.0.1:19302
node3 RPC reachable at http://127.0.0.1:19303

=== 3. Mine blocks on node1 to mature alice's coinbase ===
node1 mined 12 blocks, tip height now 12

=== 4. Wait for node2 and node3 to sync via P2P ===
  heights={'node1': 12, 'node2': 12, 'node3': 12} hashes={'node1': '00005814f3', 'node2': '00005814f3', 'node3': '00005814f3'}
All 3 nodes converged on the same tip height and hash.

=== 5. Transfer from alice to bob, broadcast via node1 ===
--- Review before approving ---
Network:     sixcoin-local-testnet-1
Destination: SdqUK8CkHcmTxteWG1WNojfCR597WKJ24v
Amount:      500000000 (5.00000000 coins)
Fee:         1000 (0.00001000 coins)
Inputs:      1 UTXO(s) totalling 5000000000
Change:      4499999000 back to SjrCLgSgPw1H6Xp26y2Tm7wmS3ArDMM24f
--------------------------------
broadcast txid d01e2f5d283a93c06d2c2fc4dda24d87aab7d36b6a713f003e0daf0dbc7df96b fee 1000

=== 6. Mine a confirming block and wait for propagation ===
node1 mined block, tip height now 13
  heights={'node1': 13, 'node2': 13, 'node3': 13} hashes={'node1': '0000e70432', 'node2': '0000e70432', 'node3': '0000e70432'}

=== 7. Independent balance check on all 3 nodes ===
  node1: bob's balance = 500000000
  node2: bob's balance = 500000000
  node3: bob's balance = 500000000
All 3 nodes independently computed the same balance for bob.

DEMO PASSED
```

Verificado por separado: tras terminar los 3 procesos, `Get-NetTCPConnection`
mostró los puertos 19201-19203/19301-19303 solo en estado `TimeWait` (cierre
normal), ninguno en `Listen`/`Established` -- los procesos terminaron
limpiamente, sin quedar colgados.

## 6. Instalación reproducible verificada

```
$ python -m venv <venv_temporal>
$ <venv_temporal>\Scripts\python.exe -m pip install --require-hashes -r requirements.txt -r requirements-dev.txt
...
hash-locked install OK
```

Confirmado en un entorno virtual nuevo y desechado tras la prueba: la
instalación con `--require-hashes` funciona con exactamente las 7
dependencias fijadas (2 de ejecución, 5 de pruebas incluyendo transitivas de
pytest), sin resolver nada fuera de esa lista.

## 7. Verificación de integridad de release (mecanismo, no infraestructura real)

```
$ .venv\Scripts\python.exe scripts\make_release_manifest.py > SHA256SUMS
$ .venv\Scripts\python.exe scripts\verify_release.py --manifest SHA256SUMS --root .
OK: all files match the manifest
```

`tests/test_release_integrity.py` confirma además que modificar un solo
byte en cualquier archivo listado se detecta (`HASH MISMATCH`) y produce
código de salida 1.

## 8. Lo que queda pendiente de ejecutar (no corrido en esta sesión)

Ver `docs/ROADMAP_PENDING.md` sección "Pruebas no ejecutadas en esta fase":
rendimiento bajo carga sostenida con perfiles de ancho de banda variados,
partición de red con más de 3 nodos, reorganizaciones profundas (>2
bloques), fuzzing de parsers, y cualquier medición de descentralización
real. Ninguna de estas tiene un número en este documento porque no se
ejecutaron -- no se inventó un valor para rellenar la tabla.
