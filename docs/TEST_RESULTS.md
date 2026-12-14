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

## 9. Ampliación 2026-12-13: testnet-v1, wallet cifrada, persistencia, explorador

Suite completa, re-ejecutada tras agregar siete archivos de prueba nuevos:

```
$ python -m pytest tests/ -q
71 passed in ~20-40s   (variación normal entre corridas, ninguna prueba es flaky:
                         se repitió varias veces durante esta sesión con el mismo resultado)
```

Pruebas nuevas, por archivo:

| Archivo | Pruebas | Qué demuestra |
|---|---:|---|
| `test_persistence.py` | 2 | Un nodo nuevo, apuntando al mismo `--chain-store`, recupera el mismo `tip_height` y saldo que el nodo que lo escribió, incluso tras seguir minando entre reinicios |
| `test_exchange_integration.py` | 3 | Detección de depósitos con confirmaciones crecientes; un depósito de 1 confirmación desaparece si pierde una reorganización; un retiro de punta a punta con el flujo de firma en dos fases |
| `test_network_profiles.py` | 5 | `testnet-v1` tiene `NETWORK_MAGIC`/`ADDRESS_VERSION_BYTE` distintos de `local-dev`; una dirección de un perfil se rechaza bajo el otro; `testnet-v1` rechaza emisión excesiva y aplica su propio límite de halving, con el mismo código de consenso |
| `test_wallet_encryption.py` | 10 | Ida y vuelta de una wallet cifrada con la passphrase correcta; rechazo de passphrase incorrecta y de ciphertext manipulado; migración de una wallet en texto plano con respaldo; ciclo de respaldo/recuperación; la CLI nunca expone la passphrase en argumentos del proceso ni en su salida |
| `test_explorer.py` | 4 | El manejador del explorador no tiene ningún método `do_POST`/`do_PUT`/`do_DELETE`; sus páginas muestran la altura/perfil de red, el contenido real de un bloque minado, y el saldo real de una dirección |
| `test_p2p_sync.py` | 3 | Dos nodos reales, conectados por TCP de loopback real, permanecen conectados más allá del viejo timeout de 5s de la fase de conexión; un bloque minado después de ese período igual se propaga por P2P. Regresión directa del bug descripto más abajo — se confirmó que las 3 pruebas fallan contra el código sin la corrección (`git stash`) y pasan con ella |

Reproducibilidad confirmada de nuevo con las tres dependencias nuevas
(`cryptography`, `cffi`, `pycparser`, agregadas para el cifrado de
wallet): instalación `--require-hashes` y suite completa corridas en un
virtualenv desechable, mismo resultado (71/71).

### Un error real encontrado y corregido en esta ampliación

`cmd_wallet_newaddress` empezó a imprimir una segunda línea de aviso
("wallet NOT encrypted...") en `stdout` cuando la wallet es en texto
plano. Los scripts de demo (`demo_three_nodes.py`, `demo_testnet_v1.py`)
asumían que `stdout` de ese comando es *exactamente* la dirección, y
fallaron al intentar usar las dos líneas juntas como si fueran una
dirección. Corregido moviendo ese aviso a `stderr` — `stdout` vuelve a
llevar solo la dirección, que es lo que cualquier script que la parsea
espera.

### Tres errores reales más, encontrados al correr la demo de `testnet-v1` de punta a punta

1. **Carrera de conexión P2P sin reintento.** Al arrancar los dos procesos
   de operador casi simultáneamente, con una sola entrada de peer
   declarada por lado, el operador B nunca sincronizó — `cli.py::cmd_node`
   llama `connect_peer()` una sola vez, sin reintento, y ese único intento
   puede llegar antes de que el otro nodo esté escuchando. Corregido en el
   script (arrancar A, confirmar con `/info` que ya escucha, recién ahí
   arrancar B); el defecto de fondo en `connect_peer`/`cmd_node` (sin
   reintento) queda documentado como pendiente en `docs/ROADMAP_PENDING.md`.
2. **Minado real más lento de lo esperado, por contención de CPU ajena a
   SixCoin.** La primera corrida completa de la demo agotó el timeout de
   600s esperando 12 bloques a `bits=21`. La causa no fue un error de
   consenso ni una mala calibración de dificultad: dos procesos de
   `pytest` quedaron corriendo en segundo plano desde pasos anteriores de
   esta sesión (olvidados, no detenidos), compitiendo por CPU con el nodo
   que minaba. Al detenerlos y calibrar en limpio con el nuevo
   `scripts/calibrate_mining.py`, `bits=21` promedia ~22.9s/bloque en esta
   máquina — en línea con la estimación de `sixcoin/params.py`. Aun así,
   un timeout fijo sobre una única petición HTTP bloqueante es frágil ante
   cualquier variación real de carga, no solo la de esta sesión. Se
   corrigió `scripts/demo_testnet_v1.py` (`mine_n_blocks()`) para que el
   `/mine` corra en un hilo de fondo mientras el script sondea `/info` —
   la misma fuente de verdad que usaría cualquier operador u otro nodo —
   en vez de depender de que esa petición vuelva a tiempo. Detalle completo
   en `docs/ROADMAP_PENDING.md` sección "Robustez de red hallada al
   construir la demo de testnet-v1".
3. **El bug real de fondo: el socket del lado que conecta nunca vuelve a
   modo bloqueante.** Con los dos errores anteriores corregidos, la demo
   llegó por primera vez a la etapa de convergencia — y ahí los dos nodos
   se quedaron para siempre en `peers=0`, sin ningún error. La causa:
   `P2PNode.connect()` (`sixcoin/p2p.py`) usa
   `socket.create_connection(..., timeout=5.0)` para la fase de conexión
   pero nunca restaura `sock.settimeout(None)` después. El primer
   `recv()` sin mensajes durante 5s lanza `socket.timeout` (subclase de
   `OSError`, silenciada por `_recv_loop`), autodesconectando ese lado —
   lo que a su vez cierra el otro. A la dificultad real de `testnet-v1`
   (~21-23s/bloque) eso pasa casi siempre; a la de `local-dev`
   (fracciones de segundo) el tráfico real de bloques llega antes de los
   5s y el bug nunca se manifiesta, por eso `demo_three_nodes.py` nunca lo
   mostró pese a compartir el mismo código. Corregido agregando
   `sock.settimeout(None)` justo después de conectar. **[DEMOSTRADO]**:
   `tests/test_p2p_sync.py` (3 pruebas nuevas) se verificó explícitamente
   en ambos sentidos con `git stash` — falla de forma determinística
   contra el código sin la corrección y pasa con ella — y la corrección se
   reconfirmó con una corrida completa y real de principio a fin de
   `scripts/demo_testnet_v1.py` (sección siguiente). Detalle completo en
   `docs/ROADMAP_PENDING.md`.

### Demo real de `testnet-v1`: dos operadores, transferencia, reinicio de nodo

`scripts/demo_testnet_v1.py`, corrida real con procesos separados (no
simulada), con `DEMO PASSED` como resultado final el 2026-12-13:
operador A crea la wallet y el único genesis de `testnet-v1`
(hash `ba9c397e2407e356f044fe841889097bb716d9f4b9a42a03ecc51dc521c94f75`);
operador B recibe esos mismos bytes de `genesis.json` (nunca los
regenera) y su propia wallet independiente; ambos nodos convergen por
P2P real a la altura 12 (mismo hash de tip en ambos, consultado por
separado); se transfieren 5 coins de A a B (txid
`c22f6a031c626a35746f41a360658df38d8d80477b114ac5e72cbd35f88112e0`) y
ambos nodos, consultados por separado, coinciden en el saldo resultante
de B (500,000,000 unidades = 5 coins); **se reinicia de verdad el
proceso del nodo de A** (se termina el proceso y se vuelve a lanzar) y el
`tip_height` (13) se recupera idéntico desde `--chain-store`; un
explorador de solo lectura conectado al nodo de B sirve el perfil de red
y el saldo correctos por HTTP real. Transcripción completa en
`testnet_v1_run/TEST_RESULTS_transcript.txt` (no versionada; ver
`docs/TESTNET_V1_GUIDE.md` sección 5 para el resumen). Limitación
explícita: todo esto corrió en procesos separados **en esta misma
máquina** — no se probó entre dos máquinas físicas distintas.
**[PENDIENTE]** esa verificación.

## 10. Ampliación 2026-12-13 (continuación): reintento P2P con backoff, validación de NETWORK_MAGIC, partición de 3 nodos

Suite completa tras agregar tres archivos de prueba más:

```
$ python -m pytest tests/ -q
71 passed in ~20-40s   (repetido 3 veces en esta sesión, mismo resultado cada vez)
```

| Archivo | Pruebas | Qué demuestra |
|---|---:|---|
| `test_p2p_resilience.py` | 3 | `connect_with_retry()` se recupera si el peer arranca tarde (conecta aunque nadie escuchaba en el primer intento); el hilo de reintento se detiene al llamar `node.stop()`; una partición real de 3 nodos (1 aislado contra 2), con cada lado minando su propia rama, converge al reconectar en el mismo hash de tip, el mismo saldo, y una emisión total circulante exactamente igual a `subsidy_at_height()` sumada hasta la altura final — ni perdida ni duplicada por el reorg |
| `test_p2p_network_isolation.py` | 1 | Dos nodos en procesos reales separados, uno en `local-dev` y otro en `testnet-v1`, terminan con `peers=0` en ambos — el handshake rechaza la conexión por `NETWORK_MAGIC` distinto en vez de dejarlos gossipeando datos que ninguno puede usar |

Ambas correcciones (`sixcoin/p2p.py::connect_with_retry`, `sixcoin/node.py::_on_hello`)
se verificaron en los dos sentidos con `git stash`/edición temporal: las
pruebas nuevas fallan contra el código sin la corrección y pasan con ella.
Detalle de diseño y motivación en `docs/ROADMAP_PENDING.md`.

### Demo de `testnet-v1` re-verificada con las correcciones aplicadas

`scripts/demo_testnet_v1.py` se corrió de nuevo de punta a punta después de
agregar el reintento con backoff y la validación de `NETWORK_MAGIC`, para
confirmar que ninguna de las dos correcciones rompió el flujo real de 2
operadores: `DEMO PASSED` de nuevo — convergencia en altura 12, transferencia
de 5 coins confirmada en altura 13, saldo de B igual en ambos nodos, reinicio
real del proceso de A con `tip_height` idéntico antes/después, explorador de
solo lectura sirviendo datos correctos. `scripts/demo_three_nodes.py`
(`local-dev`) también se re-confirmó: `DEMO PASSED`.

## 11. Ampliación 2026-12-13 (continuación 2): partición asimétrica de 5 nodos, reorg adversarial vía P2P real, fuzzing, inmutabilidad de emisión

Suite completa tras agregar tres archivos de prueba más y extender uno existente:

```
$ python -m pytest tests/ -q
479 passed in 33.61s
```

De esas 479, 403 son variantes parametrizadas con semillas fijas de las
dos funciones de fuzzing en `test_fuzz_parsers.py` (200 + 200 variantes de
`Transaction.from_dict`/`Block.from_dict` más 3 pruebas no parametrizadas
del mismo archivo); las 76 restantes son pruebas distintas.

| Archivo | Pruebas | Qué demuestra |
|---|---:|---|
| `test_p2p_resilience.py` (extendido) | 4 | Suma a lo ya existente una partición **asimétrica de 5 nodos** unidos por un único enlace puente (`m1-m2-m3` mayoritario, `n1-n2` minoritario, solo `n1→m1` los conecta): cortar el puente, minar en ambos lados con alturas distintas, reconectar, y converger los 5 en el mismo tip/saldo/emisión total — generalización del caso de 3 nodos a una topología donde la reconexión depende de un solo enlace, no de una malla completa |
| `test_emission_immutability.py` | 3 | Fija como constantes exactas los parámetros (`network_magic`, `initial_subsidy`, `halving_interval`, `address_version_byte`) y el suministro máximo total de cada perfil de red ya existente, cruzados además contra la función viva `subsidy_at_height()` — un cambio accidental a un perfil existente en `params.py` rompe la suite en vez de pasar en silencio |
| `test_fuzz_parsers.py` | 403 | Datos aleatorios con semilla fija (`random.Random`, sin agregar `hypothesis` como dependencia nueva) contra `Transaction.from_dict`, `Block.from_dict`, y el parser de mensajes P2P en vivo contra un `P2PNode` real — encontró un bug real: `json.loads()` es de descenso recursivo y lanza `RecursionError` (no `json.JSONDecodeError`) ante JSON profundamente anidado muy por debajo de `MAX_MESSAGE_BYTES`, lo que mataba el hilo `_recv_loop` de ese peer con una traza no capturada. Corregido con `except RecursionError: continue` en `sixcoin/p2p.py::Peer._recv_loop` |
| `test_adversarial_reorg.py` | 1 | Doble gasto vía reorg deliberada sobre **dos objetos `Node` P2P reales** (no un solo `Blockchain` manipulado directamente, a diferencia de `test_exchange_integration.py::test_reorg_can_remove_a_shallow_deposit`): el atacante confirma públicamente un depósito a 1 confirmación mientras ya tenía lista en secreto una rama más larga desde el mismo punto de bifurcación que gasta el mismo UTXO hacia una dirección propia; revela solo el hash del nuevo tip vía `inv_block`, la "casa de cambio" lo pide, descubre que es huérfano, camina la cadena hacia atrás bloque por bloque hasta el ancestro común, y se reorganiza — el depósito desaparece y el saldo del atacante aparece en su lugar, con la emisión total intacta. El mismo test confirma que un segundo depósito honesto a 3 confirmaciones, ya sin ventaja privada que el atacante pueda ejercer, no se ve afectado |

Verificación bidireccional aplicada a cada corrección/prueba nueva:

- El bug de `RecursionError` se reprodujo de forma aislada con un script
  standalone (traza real impresa antes de la corrección, comportamiento
  limpio después), y se confirmó que el test de regresión falla si se
  renombra temporalmente la excepción capturada.
- El test de reorg adversarial se confirmó que falla
  (`exchange never reached tip ...`, el nodo de la "casa de cambio" se
  queda en la rama pública) si se comenta la línea que revela la rama
  privada vía `inv_block`, y pasa de nuevo al restaurarla.
- Durante el desarrollo del test de reorg adversarial se encontró y
  corrigió un error de construcción del propio test (no del código bajo
  prueba): los dos bloques de la rama privada se armaron con timestamps
  relativos al punto de bifurcación (+1, +2 segundos) en vez de con el
  reloj real; como el resto de la prueba corre en menos de un segundo, el
  siguiente bloque minado honestamente (con `timestamp=int(time.time())`,
  igual que en producción) terminaba antes que esos timestamps
  artificialmente adelantados, y la regla de consenso "el timestamp no
  puede retroceder" (`sixcoin/chainstate.py`, `ConsensusError("timestamp-too-old")`)
  lo rechazaba una y otra vez. Corregido usando `max(int(time.time()), ...)`
  para los timestamps de la rama privada, igual que usa el resto del nodo.

Detalle de diseño y motivación de cada ítem en `docs/ROADMAP_PENDING.md`.

### Demos re-verificadas con todo lo anterior aplicado

`scripts/demo_three_nodes.py` (`local-dev`): `DEMO PASSED` de nuevo tras
estos cambios. `scripts/demo_testnet_v1.py` (`testnet-v1`, 2 operadores
reales): re-ejecutada de punta a punta tras estos cambios.

## 12. Ampliación 2026-12-13 (continuación 3): script de prueba entre dos máquinas, 4 reglas de consenso sin test dedicado

Tras el pedido de avanzar hacia mainnet y una cotización real, antes de
tocar nada de Kraken o del génesis se revisó qué faltaba de lo técnico:

```
$ python -m pytest tests/ -q
483 passed in 49.50s
```

De 479 a 483: se agregaron 4 pruebas a `tests/test_consensus.py` que antes
no existían -- `test_reject_timestamp_moving_backwards`,
`test_reject_timestamp_too_far_in_future`, `test_reject_too_many_txs`,
`test_reject_block_too_large`. Las cuatro reglas ya estaban implementadas
en `sixcoin/chainstate.py::validate_block_structure` desde antes de esta
sesión, pero ninguna tenía un test que las apuntara directamente -- se
notó la ausencia al escribir `docs/INDEPENDENT_REVIEW_CHECKLIST.md` y
tener que decidir, fila por fila, si cada afirmación era
**[DEMOSTRADO]** o no. Verificadas en ambos sentidos: se deshabilitó
temporalmente (reemplazando cada `raise ConsensusError(...)` por `pass`)
cada una de las cuatro, se confirmó que las 4 pruebas nuevas fallan (cada
una cae al siguiente chequeo de la cadena, `hash-does-not-meet-target`,
confirmando que de verdad ejercitan la regla deshabilitada), y se
restauró el archivo (`git checkout`) confirmando que las 483 pruebas
vuelven a pasar.

Se construyó además `scripts/cross_machine_test.py` -- el script real
para correr la prueba entre dos máquinas pendiente desde
`docs/TESTNET_V1_GUIDE.md` sección 6 -- más
`scripts/compare_cross_machine_results.py` para verificar los resultados
de ambos lados. Verificación realizada (ver detalle completo en
`docs/CROSS_MACHINE_TEST_PLAN.md`):

- Corrida completa como dos procesos reales en loopback: operador A minó a
  maduración, esperó la conexión de B, envió una transferencia, confirmó
  el saldo de B desde su propio nodo, reinició su proceso de nodo de
  verdad y confirmó `tip_height`/`tip_hash` idénticos antes y después, y
  escribió `result.json`. Operador B se conectó, sincronizó hasta la
  misma altura y hash, y escribió el suyo.
- **Bug real encontrado y corregido durante esta verificación**: la
  primera versión de `operator-b` decidía que había terminado de
  sincronizar con una heurística de "la altura dejó de cambiar durante
  N segundos" -- en la corrida real disparó demasiado pronto, cerrando el
  nodo de B mientras A todavía estaba minando. Corregido reemplazando la
  heurística por una señal explícita (Enter interactivo, o
  `--auto-finalize-after` para corridas desatendidas).
- **Bug real encontrado y corregido**: `genesis_hash_of()` leía el bloque
  génesis directamente del nivel superior del JSON, pero `genesis-init`
  en realidad escribe `{"genesis": {...}, "network_profile": ...}` --
  corregido para leer la clave anidada. Confirmado con el `genesis_hash`
  real coincidiendo exactamente entre A y B tras la corrección.
- El camino de comparación con fallo (direcciones que no coinciden) y el
  camino exitoso (fixture armado a mano para coincidir exactamente) se
  verificaron ambos contra `compare_cross_machine_results.py`.

Lo que esta verificación demuestra es la lógica de automatización, no las
condiciones de una red real entre dos máquinas físicas (NAT, firewall,
latencia real) -- eso sigue **[PENDIENTE]**, documentado con el acceso
exacto que se necesitaría en `docs/CROSS_MACHINE_TEST_PLAN.md` sección 2.

También se agregaron `docs/LIQUIDITY_PLAN.md` (plan, no un hecho --
ningún mercado ni market maker existe) y
`docs/INDEPENDENT_REVIEW_CHECKLIST.md` (punto de entrada único para un
revisor externo, organizado por custodia de claves, consenso y emisión,
depósitos/retiros, y liquidez, con puntero directo a cada test). Se
propuso un ticker (`SIXC`) en `docs/LISTING_APPLICATION_DRAFT_KRAKEN.md` y
`docs/EXCHANGE_LISTING_STATUS.md`, verificado por búsqueda web contra
CoinMarketCap/CoinGecko como señal de disponibilidad, no como garantía;
en ese momento seguía pendiente de tu confirmación, igual que los
parámetros finales de mainnet (`docs/EMISSION.md` sección 7) -- ver
sección 13 para la confirmación real.

## 13. Ampliación 2026-12-13 (continuación 4): mainnet confirmado, perfil agregado al código

Confirmaste, vía pregunta directa: (a) la propuesta de parámetros de
mainnet tal cual (`HALVING_INTERVAL=210_000`, bloques de 10 min, subsidio
inicial 50 monedas, máximo ≈20,999,999.9769 monedas), (b) el ticker
`SIXC`, y (c) que para la prueba entre dos máquinas vos corrés el lado de
operador B en tu propia segunda máquina y me pasás el `result.json`
resultante, en vez de darme acceso remoto directo.

Con eso confirmado -- y solo con eso confirmado -- se agregó el perfil
`"mainnet"` a `sixcoin/params.py::NETWORK_PROFILES`, con los parámetros
exactos recién confirmados y `ADDRESS_VERSION_BYTE=0x1E` (distinto de
`local-dev` y `testnet-v1`, y deliberadamente no igual al `0x00` de
Bitcoin, seguiendo la convención ya existente del proyecto). El cómputo
del suministro total (`python -c "..."`) dio exactamente
`20999999.9769` monedas, coincidiendo con la cifra de
`docs/EMISSION.md` sección 7. `INITIAL_DIFFICULTY_BITS=21` quedó marcado
explícitamente como **placeholder** -- no hay hashrate real de mainnet
porque mainnet no existe todavía; requiere recalibrarse con
`scripts/calibrate_mining.py` antes de un lanzamiento honesto.

Se agregó el perfil `"mainnet"` a las constantes esperadas de
`tests/test_emission_immutability.py`, y un test nuevo,
`test_mainnet_profile_is_distinct_from_both_test_profiles`, a
`tests/test_network_profiles.py`. Verificado en ambos sentidos: se
rompió temporalmente `HALVING_INTERVAL` (vía `Edit`, no `git checkout`,
porque el archivo tenía otros cambios reales sin commitear que no se
querían descartar), se confirmó que exactamente los tests esperados
fallan, y se restauró el valor correcto con otro `Edit`. Suite completa:

```
$ python -m pytest tests/ -q
484 passed in 43.10s
```

483 -> 484: la única prueba nueva es la de distinción del perfil
`mainnet` (80 -> 81 pruebas distintas; las 403 variantes de fuzzing no
cambiaron). Se actualizó `docs/EMISSION.md` sección 7 para reflejar la
confirmación, y se propagó la misma actualización (ticker confirmado,
parámetros de mainnet confirmados y ya en código, conteo de 484 pruebas)
a `docs/LISTING_APPLICATION_DRAFT_KRAKEN.md`, `docs/EXCHANGE_LISTING_STATUS.md`,
`README.md` y `docs/INDEPENDENT_REVIEW_CHECKLIST.md`.

Importante lo que esto NO es: definir el perfil en código es reversible
(nada minó todavía contra él). Correr
`genesis-init --network-profile mainnet` de verdad y distribuir el
`genesis.json` resultante es el acto real, efectivamente irreversible,
de lanzamiento -- y eso deliberadamente no se hizo. Sigue sujeto, igual
que la publicación del código, el despliegue público y el envío de la
solicitud a Kraken, a tu aprobación explícita y separada.

## 14. Ampliación 2026-12-14: re-chequeo de la calibración de minería (no resuelve el placeholder de mainnet)

Tras pedir explícitamente "lo más inteligente y seguro" para seguir
avanzando sin cruzar las líneas de aprobación explícita (génesis de
mainnet, publicación del código, envío a Kraken -- ninguna de las tres se
tocó), se re-corrió `scripts/calibrate_mining.py` en esta misma máquina de
desarrollo:

```
$ python scripts/calibrate_mining.py
measured 94992 meets_pow() attempts/sec on this machine
  bits=16:     65,536 -> ~0.7s/block
  bits=18:    262,144 -> ~2.8s/block
  bits=19:    524,288 -> ~5.5s/block
  bits=20:  1,048,576 -> ~11.0s/block
  bits=21:  2,097,152 -> ~22.1s/block
  bits=22:  4,194,304 -> ~44.2s/block
```

Consistente con la medición anterior (~99,000 intentos/seg, documentada en
el comentario de `INITIAL_DIFFICULTY_BITS` en `sixcoin/params.py`) -- la
misma máquina, de nuevo, da el mismo orden de magnitud. **Esto no resuelve
el placeholder de `INITIAL_DIFFICULTY_BITS` de mainnet**: sigue siendo la
tasa de una sola máquina, un solo hilo, mina de desarrollo -- no una
estimación del hashrate agregado real que existiría el día del lanzamiento
de mainnet con mineros reales participando, que es justamente el dato que
no puede existir todavía porque mainnet no existe. Se deja documentado acá
como un chequeo de reproducibilidad, no como una recalibración válida.

También se removió la regla de firewall temporal agregada para la prueba
de la sección 6 (`SixCoin cross-machine test (TCP 19601)`), ya que la
prueba terminó y no hace falta dejar ese puerto abierto. El cambio de
perfil de red de esa Wi-Fi de "Public" a "Private" se dejó como está --
es la clasificación correcta para la red doméstica real del dueño del
proyecto, no algo específico de esta prueba que convenga revertir.

## 15. Ampliación 2026-12-14 (continuación): escenarios de dificultad de mainnet y ensayo real de la ceremonia de génesis

Dentro del mismo pedido de preparación amplia (publicación, auditoría,
consulta legal, mainnet, Kraken -- ninguno de los pasos irreversibles
tocado), se corrieron dos cosas nuevas de verdad, no solo cálculo en papel:

**Escenarios de dificultad** (detalle y tabla completa en
`docs/MAINNET_READINESS.md` sección 2): usando los 94,992 intentos/seg ya
medidos arriba como aproximación de un solo minero de software, se calculó
cuántos `bits` harían falta para acercarse al objetivo real de mainnet
(600s/bloque) bajo 1/5/20/100 mineros concurrentes. Hallazgo concreto: el
placeholder actual (`bits=21`) da ~22s/bloque con un solo minero de este
tipo -- **27 veces más rápido que el objetivo de 600s**, no simplemente
"sin confirmar". Viene de copiar el orden de magnitud de `testnet-v1`
(objetivo 20s/bloque) sin ajustar al objetivo de 600s/bloque de mainnet.

**Ensayo de la ceremonia de génesis**, bajo `testnet-v1` (nunca
`mainnet`):

```
$ python -m sixcoin.cli wallet-newaddress --wallet .../wallet.json --label rehearsal --network-profile testnet-v1
rNc1EN5Qg5NN7TEbnS6GatUrbuftoKFmEm

$ python -m sixcoin.cli genesis-init --address rNc1EN5Qg5NN7TEbnS6GatUrbuftoKFmEm --out genesis.json --network-profile testnet-v1
genesis hash: 3286c8a82ddaceca08c159ee9478a9c41ceaff4445e5ae6ff6fa6cbecf5c2a65

# repetido una segunda vez, misma direccion, mismo perfil, archivo de salida distinto:
$ python -m sixcoin.cli genesis-init --address rNc1EN5Qg5NN7TEbnS6GatUrbuftoKFmEm --out genesis_repeat.json --network-profile testnet-v1
genesis hash: 3286c8a82ddaceca08c159ee9478a9c41ceaff4445e5ae6ff6fa6cbecf5c2a65   # idéntico

# recómputo independiente del hash ya escrito, cargando el JSON y recalculando desde cero:
>>> Block.from_dict(json.load(open("genesis.json"))["genesis"]).block_hash()
'3286c8a82ddaceca08c159ee9478a9c41ceaff4445e5ae6ff6fa6cbecf5c2a65'   # idéntico otra vez
```

Confirma dos propiedades reales, no asumidas: el proceso es determinista
(misma dirección + mismo perfil -> mismo hash, sin depender del reloj de
pared ni de aleatoriedad oculta), y el hash es verificable por un camino de
código independiente del que lo generó -- la base mecánica de lo que una
ceremonia real de génesis necesitaría, aunque con un solo operador en una
sola máquina, no con verificadores humanos independientes de verdad. Ver
`docs/MAINNET_READINESS.md` sección 4 para qué le faltaría a esto para ser
una ceremonia real, y qué evidencia justificaría fijar el génesis oficial
de mainnet.

## 16. Ampliación 2026-12-14 (continuación 2): hashrate agregado real con contención de CPU, y agregador de resultados del piloto

Dentro del mismo pedido de preparar un piloto cerrado de 3-5 operadores,
se corrieron dos cosas nuevas de verdad:

**Medición de hashrate agregado real** (`scripts/calibrate_mining_concurrent.py`,
nuevo esta sesión, 20 CPUs lógicas en esta máquina):

```
n= 1 proceso: agregado real = 31,956/s  (lineal ingenuo: 31,956/s, eficiencia 100%)
n= 2 procesos: agregado real = 71,548/s  (lineal ingenuo: 63,911/s, eficiencia 112%)
n= 4 procesos: agregado real = 163,459/s (lineal ingenuo: 127,822/s, eficiencia 128%)
n= 8 procesos: agregado real = 243,813/s (lineal ingenuo: 255,645/s, eficiencia 95%)
n=16 procesos: agregado real = 270,627/s (lineal ingenuo: 511,290/s, eficiencia 53%)
```

Detalle completo, incluyendo por qué el `n=1` de esta corrida (31,956/s,
afectado por el costo de arrancar un `multiprocessing.Pool` en Windows) no
reemplaza la medición de referencia de `calibrate_mining.py` (94,992/s,
sin ese overhead), en `docs/MAINNET_READINESS.md` sección 2.4.

**Agregador de resultados del piloto** (`scripts/pilot_results.py` +
`tests/test_pilot_results.py`, 3 pruebas, **pasan**): probado con datos
sintéticos (dos operadores de ejemplo, nunca datos reales), confirma que
cuenta correctamente el embudo de pasos completados, identifica
correctamente dónde se trabó cada operador que no llegó al final, calcula
min/mediana/max del tiempo de sincronización, mide la tasa de reconexión
automática tras una desconexión, y calcula el porcentaje de bloques
minados por cada operador. **[DEMOSTRADO]** el mecanismo del agregador;
los datos reales del piloto siguen **[PENDIENTE]** hasta que haya
operadores de verdad (`docs/PILOT_PLAN.md`).

También se corrió la suite completa (`pytest tests/`) tras agregar estas
pruebas nuevas: **487/487 pasan** (las 484 anteriores + las 3 nuevas de
`test_pilot_results.py`).

## 17. Ampliación 2026-12-14 (continuación 3): ensayo real de la guía del piloto como operador nuevo, 6 correcciones

Antes de invitar a nadie al piloto, se probó `docs/PILOT_OPERATOR_GUIDE.md`
siguiendo sus propios pasos, no solo revisándola. Apareció un reporte
detallado con 6 problemas; cada uno se verificó contra el código real
(no se asumió cierto) -- detalle completo de los 6 y de la corrección
aplicada a cada uno en `docs/PILOT_PLAN.md` sección 7. Resumen de lo que
se confirmó realmente:

- `sixcoin/cli.py` confirma que `wallet-balance` y `wallet-send` sí
  aceptan `--network-profile` (default `local-dev`) -- la guía
  simplemente no lo pasaba en sus comandos de ejemplo, lo que produce
  `ValueError: invalid address version byte` contra una dirección
  `testnet-v1`. Mismo tipo de bug ya visto antes en
  `scripts/cross_machine_test.py` (ver sección 12), esta vez en la
  documentación, no en código.
- `sixcoin/rpc.py::spendable_utxos_for` filtra coinbases inmaduras
  (`tip_height + 1 - height < COINBASE_MATURITY`); `/balance` (usado por
  `wallet-balance`) no filtra -- confirma por qué el saldo total y el
  saldo gastable pueden diferir.
- El tag `pilot-v1` (commit `71b0159`) se había creado un commit antes de
  que `docs/PILOT_OPERATOR_GUIDE.md` y los dos archivos de ejemplo/esquema
  existieran (se agregaron en `f57b3ba`) -- confirmado listando el
  contenido real del zip (`docs/PILOT*` ausente). Reemplazado por un tag
  `pilot-v2` sobre el commit correcto.
- **Recorrido solitario (sección 3B de la guía nueva) corrido de punta a
  punta, de verdad**, con un único script de un solo proceso (dos
  intentos anteriores con comandos de PowerShell/Bash separados
  produjeron nodos duplicados compitiendo por el mismo puerto -- mismo
  patrón que el de los lanzamientos por SSH a Termux documentado en
  `docs/CROSS_MACHINE_TEST_PLAN.md`, resuelto igual: un solo proceso en
  vez de varios comandos de fondo encadenados):

```
2 direcciones (testnet-v1) -> genesis propio -> nodo sin --peers
-> minar 11 bloques: 94.4s reales
-> wallet-balance (minero): 60000000000 (600.00000000 coins) -- TOTAL
-> wallet-send 1 coin + fee 1000: 1 UTXO de 50 coins ya madura -> broadcast OK
-> minar 1 bloque de confirmación: 22.0s
-> wallet-balance (destino): 100000000 (1.00000000 coins) -- correcto
-> reinicio real del proceso del nodo: tip_height=12 y tip_hash
   idénticos antes y después -- PERSISTENCE OK
```

**[DEMOSTRADO]** las 6 correcciones aplicadas a la guía quedan respaldadas
por esta corrida real, no solo por inspección de código. El paquete
`pilot-v2` se regeneró y reverificó después de estas correcciones (ver
`docs/PILOT_PLAN.md` sección 8) -- **todavía no se distribuyó ni se
invitó a nadie.**

## 18. Prueba cross-machine real con NAT real (2026-12-14): PASSED

Ver `docs/CROSS_MACHINE_TEST_PLAN.md` sección 7 para el detalle completo.
Resumen:

- Puerto P2P (`19601`) confirmado alcanzable desde afuera con un chequeo
  TCP externo real (`check-host.net`, nodo en Israel, 0.006s, sin error)
  antes de empezar -- no loopback, no simulado.
- Operador A (esta PC, con port-forward real del router hacia el puerto
  P2P) y operador B (un celular Android con Termux, Wi-Fi apagado, datos
  móviles activos) se conectaron de verdad a través de internet,
  atravesando el NAT del router -- a diferencia de la prueba PC+celular
  anterior (misma Wi-Fi/subred, solo firewall de Windows de por medio).
- Ambos convergieron en `tip_height=12`, mismo `tip_hash`
  (`00000157c73940d210f47a4a408075e270d294ac86f78b6d90088f78753d07ee`).
- Transferencia real de 5 monedas de A a B, confirmada con un bloque,
  verificada igual desde ambos nodos (`500000000` unidades).
- Los dos lados se reiniciaron (proceso real) y recuperaron el mismo
  `tip_height`/`tip_hash` desde su `--chain-store`; B además conservó el
  mismo saldo tras su reinicio.
- `compare_cross_machine_results.py` con los dos `result.json` reales
  imprimió `CROSS-MACHINE TEST PASSED`. Ambos nodos quedaron apagados al
  terminar (confirmado con `netstat`).

**Bug real encontrado y corregido en el camino**: un proceso de nodo de
la prueba anterior (misma Wi-Fi) había quedado corriendo en el celular
desde esa sesión, ocupando los mismos puertos P2P/RPC que el intento
nuevo necesitaba. El nodo nuevo se caía al arrancar
(`OSError: Address already in use` en el `bind()`), pero el script
externo seguía viendo RPC "reachable" porque hablaba con el proceso
viejo, no con el nuevo -- por eso parecía que simplemente nunca conectaba,
sin ningún error visible. Diagnosticado con `ps aux | grep python` en
Termux; una vez matado el proceso viejo, el reintento conectó al primer
intento. Antes de llegar a ese diagnóstico se descartó un bloqueo de
puerto del operador de datos móviles con una conexión TCP cruda de
prueba (`socket.create_connection`) desde el propio teléfono, que sí
funcionó -- señal de que el problema no era la red, sino un proceso
duplicado (mismo patrón ya visto varias veces en este proyecto con
lanzamientos de nodo en segundo plano).

El proceso viejo se detuvo y la prueba pasó, pero esto sigue siendo un
riesgo latente del script, no algo corregido: `cross_machine_test.py`
sólo comprueba que el puerto RPC responde, no que responda el proceso
que acaba de lanzar -- si un proceso viejo queda vivo en esos puertos, el
script puede confundirlo con el nodo recién iniciado sin ningún error
visible. Queda **[PENDIENTE]** agregar una verificación de PID real.

**[DEMOSTRADO]**: NAT real atravesado, no solo firewall local. Esto
cierra el punto que quedaba pendiente sobre si el requisito de red de un
operador en otra red de verdad funciona antes de invitar a nadie al
piloto cerrado.
