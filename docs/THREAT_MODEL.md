# Modelo de amenazas — SixCoin (prototipo de red local)

Alcance: una red de 3 nodos en `127.0.0.1`, monedas sin valor. Este
documento no cubre amenazas que solo existen en una red pública (ver
`docs/SECURITY_COMPARISON.md` sección 3, seguridad económica).

Cada mitigación está marcada **[DEMOSTRADO]**, **[ESTIMADO]** o
**[PENDIENTE]** igual que en los otros documentos.

## 1. Atacantes y objetivos

| Atacante | Objetivo | Dentro de alcance de este documento |
|---|---|---|
| Par malicioso en la red P2P | Hacer caer un nodo (DoS), inundarlo, enviar bloques/tx inválidos | Sí |
| Emisor de transacciones | Doble gasto, gastar fondos ajenos, crear monedas de la nada | Sí |
| Minero | Reescribir historial reciente (reorg), reclamar recompensa excesiva | Sí |
| Atacante de la wallet | Phishing/ingeniería social para mover fondos, robo del archivo de claves | Parcial: el mecanismo de firma sí; robo de archivo en disco no (ver ROADMAP_PENDING) |
| Atacante de cadena de suministro de software | Modificar el código o una dependencia antes de que el usuario lo instale | Parcial: mecanismo de verificación de integridad sí; infraestructura real de publicación no |
| Atacante cuántico | Romper ECDSA con un computador cuántico suficientemente grande | Fuera de alcance de una demostración ejecutable hoy; solo el mecanismo híbrido se prueba |

## 2. Transacciones y bloques

| Amenaza | Defensa | Prueba ejecutada | Resultado |
|---|---|---|---|
| Firma ECDSA inválida o de otra clave | `verify_non_coinbase_input` recalcula el sighash y verifica contra el hash160 de la salida referenciada | `test_consensus.py::test_reject_invalid_signature_in_block` | **[DEMOSTRADO]** rechazado |
| Doble gasto dentro de un bloque | Conjunto `spent_in_block` en `chainstate._validate_and_apply_txs` | `test_consensus.py::test_reject_double_spend_within_block` | **[DEMOSTRADO]** rechazado |
| Doble gasto a través del mempool | `Mempool._spent_outpoints` | smoke test (ver transcript), `test_wallet_security.py` indirectamente | **[DEMOSTRADO]** rechazado |
| Emisión de coinbase excesiva | Recalculo independiente de `subsidy_at_height(h) + fees` | `test_consensus.py::test_reject_excessive_coinbase`, `test_emission.py::test_excessive_reward_rejected_at_every_height` | **[DEMOSTRADO]** rechazado |
| Gasto de coinbase inmaduro | `COINBASE_MATURITY` chequeado en el lookup de UTXO durante la validación de bloque | `test_consensus.py::test_coinbase_maturity_enforced` | **[DEMOSTRADO]** rechazado |
| Ambigüedad de árbol Merkle vía txid duplicado (CVE-2012-2459) | Rechazo explícito de txids duplicados en un bloque | `test_consensus.py::test_reject_duplicate_txid_in_block` | **[DEMOSTRADO]** rechazado |
| Bloque sin PoW válido | `Block.meets_pow()` | `test_consensus.py::test_reject_bad_pow` | **[DEMOSTRADO]** rechazado |
| Reorganización que corrompe el estado a mitad de camino | Snapshot de UTXO antes de cualquier intento de reconexión; `utxo.restore()` si falla o no gana | `test_consensus.py::test_reorg_switches_to_more_work_and_preserves_balances` | **[DEMOSTRADO]** — ver nota de diseño abajo |

**Nota de diseño (reorg):** la primera versión de `chainstate.accept_block`
tenía un error real: validaba la estructura de un bloque de una rama
lateral pero nunca re-ejecutaba sus transacciones contra el estado UTXO
correcto de esa rama antes de aceptarlo, y `reorganize_to` no tenía
mecanismo de rollback si una reconexión fallaba a mitad de camino —— podía
dejar el UTXO set corrupto. Se corrigió antes de escribir las pruebas:
ahora *todo* bloque (extienda la punta o no) se valida mediante una
repetición completa desde el punto de bifurcación sobre una copia
("snapshot") del UTXO set, y solo se compromete si el resultado tiene más
trabajo acumulado que la cadena activa; cualquier fallo restaura el
snapshot exactamente. Se documenta aquí porque es exactamente el tipo de
error que una auditoría externa (ver sección "qué evidencia exigiría" en
`SECURITY_COMPARISON.md`) debería buscar — y porque esta sesión no tuvo esa
auditoría externa.

## 3. Abuso de red / DoS

| Amenaza | Defensa | Prueba | Resultado |
|---|---|---|---|
| Mensaje de tamaño arbitrario (agotar memoria) | `MAX_MESSAGE_BYTES`, chequeado contra el buffer *antes* de intentar parsear JSON | `test_dos_resilience.py::test_oversized_message_disconnects_peer_without_crashing` | **[DEMOSTRADO]**: la conexión se cierra, el nodo sigue sirviendo a otros pares |
| Inundación de mensajes de un solo par | Token-bucket por conexión (`PEER_RATE_LIMIT_MSGS_PER_SEC`/`BURST`), descarta exceso, corta tras abuso sostenido | `test_dos_resilience.py::test_rate_limited_peer_does_not_block_legitimate_peers` | **[DEMOSTRADO]**: un par bien comportado sigue siendo atendido durante la inundación |
| Exceso de conexiones entrantes | `MAX_PEER_CONNECTIONS` chequeado en `accept()`, antes de crear hilo o buffer | `test_dos_resilience.py::test_max_peer_connections_enforced` | **[DEMOSTRADO]** rechazado |
| Mempool sin límite (agotar memoria vía transacciones) | `MEMPOOL_MAX_TXS` | cubierto por `mempool.py::Mempool.accept`, sin prueba de carga dedicada | **[ESTIMADO]**: el límite existe y se ejecuta, pero no se midió el comportamiento exacto bajo saturación sostenida (ver `docs/TEST_RESULTS.md`, limitaciones) |
| Validación costosa antes de chequeos baratos | Orden fijo: tamaño → estructura → PoW (barato) → firmas/UTXO (caro) en `validate_block_structure` antes de `_validate_and_apply_txs` | Implícito en el orden del código, no medido por separado con temporización | **[PENDIENTE]**: falta un benchmark explícito de "cuánto CPU cuesta un bloque malformado vs. uno válido" |

## 4. IA fuera del consenso y la firma

No aplica una tabla de amenaza/defensa porque no existe el componente: este
repositorio no integra ningún modelo de lenguaje ni agente de IA en ninguna
ruta de ejecución de consenso, mempool, red o firma. Verificable con
`grep -ri "openai\|anthropic\|\bllm\b\|gpt" sixcoin/` (sin resultados fuera
de comentarios de documentación). Por lo tanto no hay superficie donde una
instrucción incrustada en un documento, enlace o mensaje externo pudiera
adquirir permisos: no hay permisos de IA que adquirir. **[DEMOSTRADO]** por
ausencia verificable de código, no por una prueba en tiempo de ejecución.

## 5. Wallet

Ver tabla en `docs/SECURITY_COMPARISON.md` sección 4. Resumen de amenazas
específicas:

| Amenaza | Defensa | Resultado |
|---|---|---|
| Destino/monto cambiado después de la aprobación humana | El sighash liga red+entradas+salidas; cualquier cambio invalida la firma | **[DEMOSTRADO]** (`test_wallet_security.py`) |
| Ingeniería social ("una llamada/video pide mover fondos") | No existe ningún camino de código desde texto/voz/video hacia mover fondos; la única entrada válida es una clave privada que firma localmente | **[DEMOSTRADO]** por ausencia de superficie — no hay API de "aprobar por voz" que deshabilitar porque nunca se construyó una |
| Pérdida de una sola clave en cuentas de alto valor | Multisig m-de-n disponible (`TxOut.to_multisig`) | **[DEMOSTRADO]** el mecanismo; adopción/política de uso es decisión del usuario, no del protocolo |
| Robo del archivo `wallet.json` en disco | Ninguna — claves en texto plano | **[PENDIENTE]**, documentado sin excusas en `ROADMAP_PENDING.md` |

## 6. Cadena de suministro de software

| Amenaza | Defensa en este prototipo | Resultado |
|---|---|---|
| Dependencia de PyPI comprometida | Versiones fijadas con hash en `requirements.txt` (`pip install --require-hashes`) | **[DEMOSTRADO]** mecanismo; **[PENDIENTE]** auditoría de las dependencias mismas |
| Binario/paquete modificado en tránsito | `scripts/sbom.py` + `scripts/verify_release.py` comprueban SHA-256 contra una lista firmada | **[DEMOSTRADO]** que una modificación es detectada (`tests/test_release_integrity.py`); **[PENDIENTE]** una infraestructura real de firmantes múltiples independientes |

## 7. Poscuántico

Ver `docs/SECURITY_COMPARISON.md` sección 6. El riesgo modelado es: un
atacante con un computador cuántico suficientemente grande rompe ECDSA
(algoritmo de Shor) y puede gastar cualquier UTXO cuya clave pública ya sea
públicamente visible (en SixCoin, como en Bitcoin, la clave pública se
revela en el momento de gastar, no antes). La mitigación prototipada
(exigir también una firma ML-DSA) no protege retroactivamente claves ya
expuestas; solo protege transacciones futuras una vez activada. Este es el
mismo límite que enfrenta cualquier esquema híbrido de migración, Bitcoin
incluido si alguna vez lo adopta.
