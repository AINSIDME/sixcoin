# Esquema de `pilot_results/operator-<id>.json`

Cada operador del piloto cerrado completa un archivo con este esquema (a
mano, copiando `docs/PILOT_RESULT_EXAMPLE.json` como plantilla) y te lo
manda de vuelta por el canal que coordines con cada uno. `scripts/pilot_results.py`
lee todos los archivos de una carpeta (`pilot_results/` por default,
ya en `.gitignore` porque son datos de personas reales, no código) y arma
un resumen agregado — ver sección 2 de `docs/PILOT_PLAN.md`.

| Campo | Tipo | Significado |
|---|---|---|
| `operator_id` | string | Un alias corto, no un nombre real (ej. "op-1") |
| `hardware` | string | Descripción libre (SO, CPU, cuántos núcleos) |
| `steps` | objeto de `nombre_paso -> bool` | Ver la lista fija de pasos abajo |
| `blocked_at` | string o `null` | Nombre del paso donde se trabó, si alguno |
| `blocker_description` | string | Texto libre: qué pasó exactamente |
| `sync_seconds` | número o `null` | Tiempo real desde que arrancó el nodo hasta que `tip_height` coincidió con la red |
| `reconnect_test` | objeto | `{"disconnected": bool, "reconnected_automatically": bool, "seconds_to_reconnect": número o null}` |
| `reused_network_again` | bool | Si volvió a conectarse/minar en un día distinto del primero |
| `blocks_mined_by_me` | entero | Cuántos bloques encontró este operador (para el dato de concentración de minería) |
| `notes` | string | Cualquier otra cosa que quiera reportar |

Pasos fijos esperados en `steps` (mismo orden que
`docs/PILOT_OPERATOR_GUIDE.md`): `received_package`, `verified_hashes`,
`installed_deps`, `tests_passed`, `node_started`, `synced_with_network`,
`wallet_created`, `mined_first_block`, `sent_test_tx`, `received_test_tx`,
`restarted_node`, `balance_correct_after_restart`.

Un paso ausente del objeto se trata como no alcanzado (no completado), no
como un error.
