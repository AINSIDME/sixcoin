# Checklist de preparación para revisión independiente

Punto de entrada para un auditor o revisor externo que todavía no vio este
proyecto. Organizado por las cuatro áreas que más importan para evaluar si
esto es seguro para manejar fondos reales -- custodia de claves, consenso y
emisión, depósitos/retiros, y liquidez -- con un puntero directo al código
y al test que respalda cada afirmación. Nada acá reemplaza una auditoría
real: es la guía de por dónde empezar una.

Convención del proyecto, repetida en todos los documentos: **[DEMOSTRADO]**
significa que un test de este repositorio lo verificó realmente, no que un
tercero lo revisó; **[ESTIMADO]** es aritmética explícita a partir de
supuestos declarados; **[PENDIENTE]** es algo no abordado todavía.

## 1. Custodia de claves

| Afirmación | Evidencia | Estado |
|---|---|---|
| Las claves privadas nunca salen del proceso de la wallet; el nodo nunca las ve | `sixcoin/wallet.py` (firma ocurre en `approve_and_sign`, el nodo solo recibe la tx ya firmada vía RPC) | **[DEMOSTRADO]** por inspección de código -- no hay ningún campo de clave privada en ningún mensaje RPC o P2P |
| Firma en dos fases: se revisa destino/monto exacto antes de firmar | `prepare_send()` + `approve_and_sign()` (`sixcoin/wallet.py`), `human_summary()` se imprime siempre antes de pedir confirmación en `cli.py::cmd_wallet_send` | **[DEMOSTRADO]** `tests/test_wallet_security.py` |
| La firma protege monto y destino contra manipulación post-firma | | **[DEMOSTRADO]** `tests/test_wallet_security.py::test_tampering_after_signing_invalidates_signature`, `test_tampering_amount_after_signing_invalidates_signature` |
| Cifrado en reposo opcional (AES-256-GCM + scrypt, vía `cryptography`) con migración/respaldo/recuperación | `sixcoin/wallet.py::migrate_to_encrypted` | **[DEMOSTRADO]** `tests/test_wallet_encryption.py` |
| El cifrado es opcional, no el default | `cli.py::cmd_wallet_newaddress` avisa explícitamente si la wallet no está cifrada | **[DEMOSTRADO]**; **[PENDIENTE]** hacerlo obligatorio por default |
| Firma poscuántica híbrida disponible (ECDSA + ML-DSA-44 / FIPS 204) | `sixcoin/crypto.py`, `sixcoin/wallet.py` (`use_hybrid_pq`) | **[DEMOSTRADO]** `tests/test_hybrid_pq.py` |
| HSM / billetera de hardware | -- | **[PENDIENTE]** -- no se puede probar sin hardware real; no abordado |
| Auditoría externa de esta implementación | -- | **[PENDIENTE]** -- ningún tercero revisó nada de lo anterior |

## 2. Consenso y emisión

| Afirmación | Evidencia | Estado |
|---|---|---|
| El subsidio por bloque es una función pura de la altura, sin override posible | `sixcoin/params.py::subsidy_at_height` -- ningún mensaje de red tiene un campo para un subsidio alternativo | **[DEMOSTRADO]** por inspección + `tests/test_emission.py` en los límites exactos de cada halving |
| El suministro máximo de cada perfil de red existente no puede cambiar por accidente | `sixcoin/params.py::NETWORK_PROFILES` | **[DEMOSTRADO]** `tests/test_emission_immutability.py` -- fija como constantes exactas los parámetros y el suministro total de cada perfil, cruzado contra la función viva `subsidy_at_height()` |
| Fork choice por trabajo acumulado (cumulative chainwork), no por longitud de cadena | `sixcoin/chainstate.py::accept_block` | **[DEMOSTRADO]** `tests/test_consensus.py` |
| Rechazo de firma inválida, doble gasto dentro de un bloque, PoW inválido, txid duplicado, coinbase excesiva, maduración de coinbase | `sixcoin/chainstate.py` | **[DEMOSTRADO]** `tests/test_consensus.py` |
| Rechazo de timestamp inválido (retrocede, o demasiado en el futuro) y de bloque/cantidad de txs excesiva | `sixcoin/chainstate.py` (`ConsensusError("timestamp-too-old")`, `"timestamp-too-far-in-future"`, `"block-too-large"`, `"too-many-txs"`) | **[DEMOSTRADO]** `tests/test_consensus.py::test_reject_timestamp_moving_backwards`, `test_reject_timestamp_too_far_in_future`, `test_reject_too_many_txs`, `test_reject_block_too_large` -- agregados al escribir este checklist, al notar que antes solo se ejercitaban indirectamente (el fix de timestamp en `tests/test_adversarial_reorg.py` lo encontró por accidente); verificados en ambos sentidos deshabilitando cada chequeo temporalmente |
| Una reorg real (no simulada a mano) conserva exactamente la emisión total | 3 y 5 nodos P2P reales, partición y reconexión | **[DEMOSTRADO]** `tests/test_p2p_resilience.py` -- suma de todos los UTXOs tras la reorg == `subsidy_at_height()` sumada hasta la altura final |
| Un atacante con una rama privada más larga puede revertir un depósito confirmado a poca profundidad, vía P2P real (no manipulación directa de un solo objeto `Blockchain`) | Dos nodos `Node` reales, reveal vía `inv_block`, resolución de huérfanos | **[DEMOSTRADO]** `tests/test_adversarial_reorg.py` -- y que un segundo depósito a más confirmaciones, sin ventaja privada restante del atacante, no se ve afectado |
| Validación de `NETWORK_MAGIC`: dos redes distintas no pueden gossipear entre sí | `sixcoin/node.py::_on_hello` | **[DEMOSTRADO]** `tests/test_p2p_network_isolation.py` (dos procesos reales, perfiles distintos) |
| El parser de mensajes P2P y el parser de tx/bloques no se caen ante entradas arbitrarias | `sixcoin/p2p.py`, `sixcoin/transaction.py`, `sixcoin/block.py` | **[DEMOSTRADO]** `tests/test_fuzz_parsers.py` (403 variantes con semillas fijas) -- encontró y corrigió un `RecursionError` real no capturado |
| Resiliencia de red: reintento de conexión con backoff, resistencia a mensajes malformados | `sixcoin/p2p.py` | **[DEMOSTRADO]** `tests/test_p2p_resilience.py`, `tests/test_dos_resilience.py` |
| Mecanismo de activación de cambios de consenso (tipo BIP9) | -- | **[PENDIENTE]** -- no existe; cualquier cambio de consenso hoy requeriría coordinación manual fuera de banda |
| Rendimiento/latencia/crecimiento de almacenamiento bajo carga sostenida | -- | **[PENDIENTE]** -- no medido todavía |
| Prueba entre dos máquinas físicas reales | `scripts/cross_machine_test.py`, `docs/CROSS_MACHINE_TEST_PLAN.md` sección 6 | **[DEMOSTRADO]** ejecutada el 2026-12-14 entre una PC Windows y un celular Android, misma LAN -- 13 bloques, convergencia de `tip_hash`, transferencia confirmada, recuperación tras reinicio real. **[PENDIENTE]** lo mismo a través de internet real (no LAN) y con más de 2 nodos |

## 3. Depósitos y retiros

| Afirmación | Evidencia | Estado |
|---|---|---|
| Un depósito se detecta y su conteo de confirmaciones crece correctamente | `sixcoin/exchange_integration.py::scan_deposits` | **[DEMOSTRADO]** `tests/test_exchange_integration.py::test_deposit_detected_with_growing_confirmations` |
| Un depósito a poca profundidad puede desaparecer en una reorg (manipulación directa de chainstate) | | **[DEMOSTRADO]** `tests/test_exchange_integration.py::test_reorg_can_remove_a_shallow_deposit` |
| El mismo riesgo, pero vía reorg adversarial real sobre P2P, con un atacante reteniendo deliberadamente una rama | | **[DEMOSTRADO]** `tests/test_adversarial_reorg.py` (ver sección 2) |
| Retiro de punta a punta (revisión humana antes de firmar, broadcast, confirmación, saldo del destinatario correcto) | `sixcoin/wallet.py` | **[DEMOSTRADO]** `tests/test_exchange_integration.py::test_withdrawal_round_trip` |
| Guía de integración para un exchange (qué significa cada campo, qué profundidad de confirmación usar) | | `docs/EXCHANGE_INTEGRATION_GUIDE.md` |
| Demo real de punta a punta, dos operadores independientes, reinicio de nodo real | | **[DEMOSTRADO]** `scripts/demo_testnet_v1.py` |
| Dos operadores en dos máquinas físicas reales | `docs/CROSS_MACHINE_TEST_PLAN.md` sección 6 | **[DEMOSTRADO]** 2026-12-14, misma LAN -- ver sección 2 arriba. **[PENDIENTE]** a través de internet real |

## 4. Plan de liquidez

Ver `docs/LIQUIDITY_PLAN.md` -- no hay nada que demostrar con código acá:
no existe mercado, no existe red pública, y las decisiones (contratar un
market maker, operar uno propio, o no tener ninguno al inicio) son tuyas,
no técnicas.

## 5. Cómo correr todo lo anterior, de una

```bash
python -m pytest tests/ -v          # 484 pruebas (81 distintas + 403 variantes de fuzzing)
python scripts/demo_three_nodes.py  # demo real de 3 nodos, local-dev
python scripts/demo_testnet_v1.py   # demo real de 2 operadores, testnet-v1
```

Para lo que todavía no se puede correr acá (red pública, dos máquinas
físicas, auditoría externa, HSM), cada fila de arriba dice exactamente qué
falta y por qué.
