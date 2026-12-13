# SixCoin vs. Bitcoin: security comparison

Revisado: 2026-12-13. Fuentes de referencia para Bitcoin Core consultadas en
esa fecha: [bitcoincore.org/en/security-advisories/](https://bitcoincore.org/en/security-advisories/),
el repositorio [github.com/bitcoin/bitcoin](https://github.com/bitcoin/bitcoin/releases),
CVE-2024-52911, CVE-2025-46597, CVE-2025-46598. La serie activa de Bitcoin
Core a esa fecha es la 30.x/31.x; **antes de cualquier decisión real, volvé a
revisar bitcoincore.org/en/releases/ para la versión exacta vigente** — los
resultados de búsqueda usados aquí fueron, en parte, inconsistentes sobre el
número de parche más reciente.

Cada fila está marcada **[DEMOSTRADO]** (probado en la red local de este
repositorio, con comando/test citado), **[ESTIMADO]** (cálculo con supuestos
explícitos) o **[PENDIENTE]** (no abordado en este prototipo).

## 0. Por qué no se partió de Bitcoin Core

Bitcoin Core es ~450,000 líneas de C++ con reglas de consenso de altísima
sensibilidad: un error de un solo bit en la validación puede dividir la red
o permitir inflación. Evalué dos caminos:

| Opción | Motivo para aceptarla | Motivo para descartarla |
|---|---|---|
| Fork de Bitcoin Core (versión fijada, p.ej. v30.x) | Hereda ~15 años de revisión de pares y fuzzing en el núcleo de consenso | Modificar ese núcleo con el nivel de revisión que tuvo el original no es alcanzable en esta sesión; un fork "parece Bitcoin" pero sin la misma rigurosidad de revisión da *falsa* confianza, peor que admitir que es un prototipo |
| Desde cero en Python, primitivas establecidas | El motor de consenso entero (~800 líneas) cabe en una revisión humana completa en una sesión; cada archivo de este repositorio es trazable línea por línea | Rendimiento muy inferior a C++; ningún hash rate de red real se puede inferir de esto |

**Decisión:** desde cero, pero reusando exactamente las mismas primitivas
criptográficas que Bitcoin Core, no reimplementándolas:

- `coincurve` → bindings de `libsecp256k1`, la misma biblioteca C constante-en-tiempo que usa Bitcoin Core para ECDSA sobre secp256k1.
- SHA-256 y RIPEMD-160 → `hashlib` (OpenSSL), igual que Bitcoin.
- `pqcrypto` → implementaciones PQClean de ML-DSA (FIPS 204) y SLH-DSA (FIPS 205), los estándares NIST finales (aprobados 2024-08-14).

Evité deliberadamente la biblioteca Python `ecdsa` pura por tener una
debilidad de canal lateral conocida y sin parche (Minerva, CVE-2024-23342)
que sus mantenedores consideran fuera de alcance.

Criterio para descartar cada decisión de diseño propia (no heredada de
Bitcoin): está documentado junto a cada módulo como un comentario "known
limitation" cuando aplica (ver `transaction.py`, `block.py`), nunca
silenciado.

## 1. Seguridad del protocolo

| Propiedad | Referencia Bitcoin | Diseño SixCoin | Prueba/métrica | Resultado | Limitaciones |
|---|---|---|---|---|---|
| Resistencia al doble gasto | UTXO + firma ECDSA por entrada, un solo gasto por salida | Igual: `transaction.py::verify_transaction` + `mempool.py` rastrea outpoints gastados | `tests/test_consensus.py::test_reject_double_spend_within_block`, `tests/test_mempool` (vía smoke test) | **[DEMOSTRADO]** a escala de laboratorio | No hay evidencia de comportamiento bajo mempools de miles de nodos reales |
| Resistencia a reorganizaciones | Regla de mayor trabajo acumulado (chainwork), no cadena más larga | Idéntica: `chainstate.py::accept_block` compara `chainwork`, nunca longitud | `tests/test_consensus.py::test_reorg_switches_to_more_work_and_preserves_balances` | **[DEMOSTRADO]** para reorgs de 1-2 bloques en red local | No se probó con reorgs profundas ni bajo partición de red adversarial sostenida |
| Resistencia a inflación indebida | Cada nodo recalcula `subsidy(height)` independientemente | Idéntico patrón, ver `docs/EMISSION.md` | `tests/test_emission.py` (límite exacto, recompensa excesiva, reorg) | **[DEMOSTRADO]** | Calendario de emisión del prototipo es deliberadamente acelerado, no es el propuesto para producción (ver EMISSION.md sección 1) |
| Resistencia a censura | Cualquier nodo puede incluir cualquier tx válida; sin lista de permitidos | Igual, sin control de acceso en el mempool más allá de validez | No probado bajo censura activa de un minero mayoritario | **[PENDIENTE]** | Requiere red pública con mineros/validadores independientes reales |
| Pérdida de claves | Sin recuperación; perder la clave privada es perder los fondos, por diseño | Igual (ver `wallet.py`); multisig m-de-n reduce el riesgo de clave única | `tests/test_transaction.py::test_multisig_requires_m_distinct_valid_signatures` | **[DEMOSTRADO]** el mecanismo multisig; **[PENDIENTE]** cualquier esquema de recuperación social/custodia (fuera de alcance deliberadamente, ver sección de phishing abajo) | — |
| Concentración de mineros | Mitigada por costo de hardware + descentralización geográfica real, medida por hashrate distribuido | PoW SHA-256d idéntico en forma; en la demo de 3 nodos, cualquiera de los 3 puede minar | Red local no tiene mineros económicamente independientes | **[PENDIENTE]** — una red de 3 procesos en una máquina no mide descentralización real | La seguridad económica requiere una red pública, explícitamente fuera de alcance de esta fase |
| Costo de alterar el historial | ≈ costo de superar el hashrate acumulado de la red honesta durante la ventana a reescribir | `block.chainwork() = 2^256/(target+1)` por bloque, sumado | **[ESTIMADO]**: con `INITIAL_DIFFICULTY_BITS=20`, costo de reescribir N bloques ≈ N × 2^20 hashes SHA-256d | No comparable en términos absolutos a Bitcoin (hashrate real ≈ cientos de EH/s); solo válido como ejemplo del mismo *mecanismo* | El costo en USD/tiempo real depende de hashrate de red pública, que este prototipo no tiene |

## 2. Seguridad de la implementación

| Propiedad | Referencia Bitcoin | Diseño SixCoin | Prueba | Resultado |
|---|---|---|---|---|
| Primitivas criptográficas auditadas | libsecp256k1 (Core), SHA-256/RIPEMD-160 de OpenSSL | Mismas bibliotecas subyacentes (`coincurve`, `hashlib`) | `tests/test_crypto.py` | **[DEMOSTRADO]** |
| Validación de firmas rechaza firma inválida | Scripts / libsecp256k1 | `transaction.py::verify_non_coinbase_input` | `tests/test_consensus.py::test_reject_invalid_signature_in_block`, `tests/test_transaction.py` | **[DEMOSTRADO]** |
| Mitigación de ambigüedad de árbol Merkle (CVE-2012-2459) | Corregida en Bitcoin Core tras el hallazgo histórico | Rechazo explícito de txid duplicado dentro de un bloque | `tests/test_consensus.py::test_reject_duplicate_txid_in_block` | **[DEMOSTRADO]** |
| Compilación reproducible / SBOM / binarios firmados | Guix build determinista, firmas GPG de desarrolladores | Ver `docs/ROADMAP_PENDING.md` y `scripts/sbom.py` | `scripts/verify_release.py` (prototipo de verificación, no infraestructura de publicación real) | **[DEMOSTRADO]** solo el mecanismo de verificación de integridad; **[PENDIENTE]** infraestructura real de firmantes múltiples |
| Resiliencia a abuso de red (DoS) | Límites de tamaño de mensaje, baneo de pares, límites de mempool | Token-bucket por par, límite de tamaño de mensaje, límite de conexiones (`p2p.py`) | `tests/test_dos_resilience.py`, `docs/TEST_RESULTS.md` | **[DEMOSTRADO]** a escala de laboratorio; **[PENDIENTE]** validación bajo tráfico de internet real |

## 3. Seguridad económica de la red

Esta sección es, por naturaleza, la que **menos** puede demostrarse en una
red local: el costo de atacar una red depende del valor de mercado de la
moneda y de cuánto hashrate/participación honesta exista, ninguno de los
cuales existe en una red de 3 procesos en una laptop.

| Propiedad | Bitcoin (evidencia pública) | SixCoin local testnet |
|---|---|---|
| Hashrate total | Cientos de EH/s, miles de operadores independientes (estimaciones de pools públicos) | 3 procesos en una máquina; hashrate total = lo que da un solo CPU moderno |
| Costo estimado de una reorganización de 6 bloques | Astronómico a precios/hashrate actuales (fuera del alcance de este documento estimarlo con precisión) | **[ESTIMADO]** trivial: cualquiera de los 3 nodos locales puede reescribir su propia cadena reciente con un script, porque todos corren en la misma máquina sin aislamiento de confianza |
| Conclusión | — | Ninguna afirmación de "tan seguro económicamente como Bitcoin" es válida en esta fase; solo se reclama paridad en las *reglas* de consenso (protocolo), nunca en el *costo real* de violarlas |

## 4. Wallet: phishing, deepfakes y transferencias engañosas

Ver `sixcoin/wallet.py` (docstring) y `tests/test_wallet_security.py`.
Resumen: firma en dos fases (`prepare_send` → mostrar → `approve_and_sign`),
el sighash liga red+entradas+salidas exactas, multisig m-de-n probado.
**[DEMOSTRADO]** el mecanismo; **[PENDIENTE]** FIDO2/WebAuthn (no aplica: este
prototipo no tiene cuentas administrativas ni capa de servicio custodial —
ver `docs/ROADMAP_PENDING.md`).

Protección en reposo de la clave privada: `wallet.json` ahora admite
cifrado autenticado opcional (AES-256-GCM + scrypt, vía la librería
mantenida `cryptography`), con migración de una wallet existente,
respaldo y recuperación probados, y la passphrase nunca viaja por
argumentos de proceso ni queda en logs (`tests/test_wallet_encryption.py`).
**[DEMOSTRADO]** el mecanismo de cifrado; sigue **[PENDIENTE]** integración
con HSM/billetera de hardware, y el cifrado sigue siendo opcional, no el
formato por defecto.

## 5. IA fuera del consenso y la firma

Este repositorio no contiene ninguna llamada a un servicio de IA/LLM en
ningún punto: `grep -ri "openai\|anthropic\|llm\|gpt" sixcoin/` no devuelve
resultados fuera de comentarios de documentación como este. No hay, por
tanto, ninguna superficie donde una instrucción incrustada en datos
externos pudiera obtener permisos — no existe el componente que los
otorgaría. **[DEMOSTRADO]** por inspección de código, no por prueba en
tiempo de ejecución (no hay nada que ejecutar).

## 6. Vía de migración poscuántica

Ver `docs/EMISSION.md` no aplica aquí; ver `tests/test_hybrid_pq.py` y el
comentario de cabecera de `sixcoin/crypto.py`. ML-DSA-44 (FIPS 204) probado
con firma/verificación/rechazo de manipulación; comparación de tamaños con
SLH-DSA en `docs/TEST_RESULTS.md`. **[DEMOSTRADO]** el prototipo híbrido en
red local; **[PENDIENTE]** cualquier plan de migración de fondos reales.

## Qué evidencia exigiría antes de considerar una red pública

1. Auditoría de seguridad independiente del motor de consenso completo (no solo de las primitivas criptográficas reusadas).
2. Varias implementaciones independientes del protocolo que converjan en el mismo consenso (monocultivo de software es un riesgo sistémico que Bitcoin mismo tiene y no resuelve).
3. Métricas de descentralización real: distribución geográfica/organizacional de mineros o validadores, no solo recuento de nodos.
4. Meses de operación pública sin incidentes de doble gasto, inflación o partición no resuelta, con monedas de valor económico real desde el inicio en un entorno de prueba pública (testnet con fe de erratas pública), antes de cualquier mainnet.
5. Revisión legal/regulatoria independiente de la emisión y custodia, fuera del alcance técnico de este documento.

Ninguna de estas cinco está abordada en esta fase; todas quedan explícitas
en `docs/ROADMAP_PENDING.md`.
