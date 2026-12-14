# SixCoin (prototipo de laboratorio)

Una criptomoneda y blockchain propias, de código abierto, construidas desde
cero en Python para una **red local de pruebas**, con el objetivo de igualar
a Bitcoin en reglas de consenso específicas y verificables —no en seguridad
económica real, que requiere una red pública (ver `docs/SECURITY_COMPARISON.md`).

**Nombre provisional, monedas sin ningún valor. No usar con fondos reales.**
Ver `docs/ROADMAP_PENDING.md` para todo lo que falta antes de considerar
siquiera una red pública de prueba. El 2026-12-14 se corrió, por primera
vez, una prueba real entre dos dispositivos físicos distintos (una PC y un
celular Android, misma red Wi-Fi) — ver `docs/CROSS_MACHINE_TEST_PLAN.md`
sección 6.

## Empezar en 2 minutos

```powershell
python -m venv .venv
.venv\Scripts\pip install --require-hashes -r requirements.txt -r requirements-dev.txt
.venv\Scripts\python -m pytest tests/ -v        # 484 pruebas (81 distintas + 403 variantes
                                                   # parametrizadas de fuzzing con semillas fijas), ~30-40 segundos
.venv\Scripts\python scripts\demo_three_nodes.py  # demo real de 3 nodos (local-dev), de punta a punta
.venv\Scripts\python scripts\demo_testnet_v1.py   # demo real de 2 operadores independientes (testnet-v1),
                                                   # con transferencia y reinicio de nodo incluidos
```

(En bash: `python3 -m venv .venv && source .venv/bin/activate && pip install --require-hashes -r requirements.txt -r requirements-dev.txt`.)

## Qué hay acá

| Documento | Contenido |
|---|---|
| `docs/SECURITY_COMPARISON.md` | Tabla de comparación con Bitcoin, propiedad por propiedad, con qué está demostrado/estimado/pendiente |
| `docs/THREAT_MODEL.md` | Modelo de amenazas: atacantes, defensas, prueba ejecutada por cada una |
| `docs/EMISSION.md` | Suministro máximo, calendario de emisión, por qué no hay llave de administrador |
| `docs/TEST_RESULTS.md` | Salida real de cada prueba y de ambas demos (3 nodos y `testnet-v1`), con los errores reales que encontraron y cómo se corrigieron |
| `docs/ROADMAP_PENDING.md` | Todo lo que falta, sin disfraz, antes de cualquier uso con fondos reales |
| `docs/EXCHANGE_LISTING_STATUS.md` | Estado real del proyecto frente a Kraken/Coinbase, requisitos oficiales verificados, y bloqueos concretos |
| `docs/EXCHANGE_INTEGRATION_GUIDE.md` | Sincronización de nodo, detección de depósitos, confirmaciones, reorgs y retiros, con las pruebas que lo demuestran |
| `docs/LISTING_APPLICATION_DRAFT_KRAKEN.md` | Borrador (en inglés, no enviado) de solicitud de listado, campo por campo |
| `docs/TESTNET_V1_GUIDE.md` | Red `testnet-v1`: identidad propia, cómo sincronizar un nodo externo, explorador de solo lectura, qué se verificó y qué queda pendiente |
| `docs/CROSS_MACHINE_TEST_PLAN.md` | Prueba real entre dos dispositivos físicos (PC + Android), qué hizo falta y qué se encontró |
| `docs/PUBLIC_TESTNET_OPERATOR_GUIDE.md` | Cómo correr un nodo de `testnet-v1` sin haber visto este repositorio antes, qué medir y a quién reportárselo |
| `docs/PILOT_PLAN.md` | Piloto cerrado con 3-5 operadores: versión exacta distribuida, qué falta para arrancar, qué se mide |
| `docs/PILOT_OPERATOR_GUIDE.md` / `docs/PILOT_INVITATION_DRAFT.md` / `docs/PILOT_RESULT_SCHEMA.md` | Guía para cada operador invitado, invitación sin enviar, y el formato de resultado que agrega `scripts/pilot_results.py` |
| `docs/MAINNET_READINESS.md` | Parámetros de mainnet confirmados vs. pendientes, escenarios de dificultad/hashrate (con medición real de contención de CPU), riesgo de concentración, ensayo real de la ceremonia de génesis, recomendación provisional de dificultad |
| `docs/PUBLISH_REVIEW.md` | Preparación para publicar en GitHub: auditoría de secretos/historial, qué incluir/excluir, licencia, cuenta vs. organización, versión identificable para revisión |
| `docs/THIRD_PARTY_LICENSES.md` | Licencias de cada dependencia de terceros |
| `docs/AUDIT_RFP.md` | Pedido de cotización de auditoría externa (borrador en inglés, no enviado) |
| `docs/LEGAL_BRIEFING_ISRAEL.md` | Resumen de una página para consulta legal en Israel (borrador en inglés, no enviado) |

## Estructura del código

```
sixcoin/
  crypto.py       # ECDSA secp256k1 (coincurve/libsecp256k1), ML-DSA-44 (FIPS 204), direcciones base58check
  params.py       # Reglas de consenso: emisión, dificultad, límites de bloque/mempool/red
  transaction.py  # Transacciones UTXO estilo Bitcoin: P2PKH, multisig m-de-n, sighash
  block.py        # Bloques, árbol Merkle, prueba de trabajo
  utxo.py         # El conjunto de UTXO (estado autoritativo)
  chainstate.py   # El motor de consenso: validación de bloques y reorganizaciones
  mempool.py      # Transacciones pendientes, con límites de tamaño
  wallet.py       # Firma en dos fases (mostrar -> aprobar -> firmar), multisig, wallet cifrada (passphrase, AES-GCM+scrypt)
  p2p.py          # Red gossip TCP con límites anti-DoS
  node.py         # Une chainstate + mempool + p2p en un nodo que corre
  rpc.py          # API HTTP local (127.0.0.1 solamente) para la wallet
  miner.py        # Minero de prueba de trabajo, simple a propósito
  exchange_integration.py  # Detección de depósitos y confirmaciones, para integradores
  cli.py          # `python -m sixcoin.cli ...`

tests/            # 484 pruebas automatizadas (pytest, incluye fuzzing parametrizado) -- ver docs/TEST_RESULTS.md
scripts/          # Demos de 3 nodos y de testnet-v1, explorador de solo lectura, SBOM, verificación de release
docs/             # Los 9 documentos de la tabla de arriba
```

`scripts/explorer.py` es un explorador de bloques mínimo y de solo lectura
(sin ningún manejador de escritura) que habla con un nodo solo a través de
su RPC existente — ver `docs/TESTNET_V1_GUIDE.md` sección 4.

## Comandos de la CLI

```powershell
# Crear la red (una vez)
python -m sixcoin.cli wallet-newaddress --wallet demo_run\wallet_a.json --label alice
python -m sixcoin.cli genesis-init --address <direccion_de_alice> --out demo_run\genesis.json

# Levantar un nodo
python -m sixcoin.cli node --host 127.0.0.1 --port 19201 --rpc-port 19301 `
    --genesis demo_run\genesis.json --peers 127.0.0.1:19202,127.0.0.1:19203

# Minar, consultar saldo, enviar (contra el RPC de cualquier nodo)
python -m sixcoin.cli wallet-mine --rpc http://127.0.0.1:19301 --address <direccion> --blocks 5
python -m sixcoin.cli wallet-balance --rpc http://127.0.0.1:19301 --address <direccion>
python -m sixcoin.cli wallet-send --rpc http://127.0.0.1:19301 --wallet demo_run\wallet_a.json `
    --frm <direccion_a> --to <direccion_b> --amount 100000000 --fee 1000
```

Ver `scripts/run_three_nodes.ps1` / `.sh` para lanzar los 3 nodos de una vez,
y `scripts/demo_three_nodes.py` para la versión automatizada con
aserciones (la que generó `docs/TEST_RESULTS.md`).

### Wallet cifrada con passphrase

```powershell
# Proteger una wallet existente (en texto plano) con una passphrase.
# La passphrase NUNCA se pasa como argumento -- solo por variable de entorno
# o, si se omite --passphrase-env, de forma interactiva (sin eco en pantalla).
$env:MI_PASSPHRASE = "..."
python -m sixcoin.cli wallet-encrypt --wallet demo_run\wallet_a.json --passphrase-env MI_PASSPHRASE

# Usarla (wallet-newaddress / wallet-send aceptan --passphrase-env igual)
python -m sixcoin.cli wallet-balance --rpc http://127.0.0.1:19301 --address <direccion>
python -m sixcoin.cli wallet-send --rpc http://127.0.0.1:19301 --wallet demo_run\wallet_a.json `
    --frm <direccion_a> --to <direccion_b> --amount 100000000 --fee 1000 --passphrase-env MI_PASSPHRASE
```

### Red `testnet-v1` (en vez de la red local de demo)

Agregar `--network-profile testnet-v1` a `genesis-init`, `node`,
`wallet-newaddress` y `wallet-send` (ver `docs/TESTNET_V1_GUIDE.md` para la
guía completa, incluida la sincronización de un nodo externo y el
explorador de solo lectura).

## Por qué desde cero y no un fork de Bitcoin Core

Ver `docs/SECURITY_COMPARISON.md` sección 0 para la justificación completa.
En resumen: el motor de consenso entero de este repositorio (~800 líneas)
cabe en una revisión humana completa; modificar Bitcoin Core con el mismo
nivel de rigor que tuvo el original no es alcanzable en una sesión, y un
fork superficial daría una falsa sensación de seguridad heredada que no
existe. Sí se reusan las mismas primitivas criptográficas que usa Bitcoin
Core (`libsecp256k1` vía `coincurve`, SHA-256/RIPEMD-160 de OpenSSL), no
reimplementaciones propias de esas partes sensibles.

## Licencia

MIT (`LICENSE`) — propuesta, ver `docs/PUBLISH_REVIEW.md` sección 3 para la
comparación contra Apache 2.0 y por qué se recomienda MIT. Licencias de
cada dependencia de terceros en `docs/THIRD_PARTY_LICENSES.md`.

## Estado de cada afirmación

Cada tabla en `docs/` marca sus filas como:
- **[DEMOSTRADO]**: hay una prueba en `tests/` o una ejecución registrada en `docs/TEST_RESULTS.md` que lo verifica.
- **[ESTIMADO]**: cálculo aritmético con supuestos explícitos, no código de consenso ejecutado.
- **[PENDIENTE]**: no abordado en este prototipo, listado en `docs/ROADMAP_PENDING.md`.

No hay afirmaciones de seguridad sin uno de esos tres rótulos.
