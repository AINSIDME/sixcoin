# Guía de `testnet-v1`: red propia, sincronización externa, explorador

Perfil de red nuevo en esta revisión (`sixcoin/params.py::NETWORK_PROFILES["testnet-v1"]`),
distinto de `local-dev` (el default histórico de este repositorio) y de
cualquier propuesta de mainnet — ver `docs/EMISSION.md` secciones 1 y 7.
Estado de cada afirmación marcado como en el resto de `docs/`.

## 1. Identidad de red

| Campo | Valor |
|---|---|
| `NETWORK_MAGIC` | `sixcoin-testnet-v1` |
| `ADDRESS_VERSION_BYTE` | `0x7A` (direcciones con un prefijo distinto de `local-dev`) |
| `HALVING_INTERVAL` | 1,000 bloques |
| `TARGET_BLOCK_TIME_SECONDS` | 20 s |
| `INITIAL_DIFFICULTY_BITS` | 21 |
| Suministro máximo | ≈ 99,999.99989 ≈ 100,000 coins |
| Tiempo hasta supply máximo | ≈ 7.6 días |

Una transacción o dirección de `testnet-v1` es rechazada explícitamente si
se usa bajo cualquier otro perfil (`local-dev` o uno de mainnet, el día que
exista). **[DEMOSTRADO]** (`tests/test_network_profiles.py`).

## 2. El genesis se crea UNA sola vez, nunca se regenera

A diferencia de la demo local (`scripts/demo_three_nodes.py`, donde cada
corrida crea su propio genesis descartable), una red real necesita que
**todos los operadores compartan exactamente los mismos bytes** de
`genesis.json` — porque el hash de género depende de la dirección de
coinbase elegida, y dos genesis distintos son, por definición, dos redes
incompatibles.

```bash
# Un solo operador, una sola vez:
python -m sixcoin.cli genesis-init --address <direccion> --out genesis.json --network-profile testnet-v1
# Ese archivo genesis.json se distribuye (no se regenera) a todo el resto.
```

## 3. Sincronizar un nodo externo

```bash
python -m sixcoin.cli node \
  --host 0.0.0.0 --port 19601 \
  --rpc-host 127.0.0.1 --rpc-port 19701 \
  --genesis genesis.json \
  --peers <host_de_un_nodo_ya_en_la_red>:<puerto> \
  --chain-store chain.json \
  --name mi-nodo
```

- `--genesis` debe ser el archivo distribuido en la sección 2, byte por
  byte (no uno generado localmente).
- `--network-profile` no hace falta pasarlo manualmente: `genesis-init`
  guarda qué perfil usó dentro del propio `genesis.json`, y `node` lo lee
  de ahí automáticamente.
- `--chain-store` persiste la cadena en disco y la re-valida por completo
  al arrancar — ver `docs/EXCHANGE_INTEGRATION_GUIDE.md` sección 1.
- El nodo obtiene los bloques que le faltan vía `get_blocks` sobre el peer
  indicado, y converge por trabajo acumulado, igual que cualquier otro
  nodo.

## 4. Explorador de solo lectura

`scripts/explorer.py` — un servidor HTTP nuevo, separado del nodo, que
solo hace peticiones `GET` contra el RPC existente del nodo (nunca
`POST /mine` ni `POST /submit_tx`, y no registra ningún manejador de
escritura: **[DEMOSTRADO]** por inspección directa en
`tests/test_explorer.py::test_explorer_handler_has_no_write_endpoint`,
que confirma que la clase manejadora no tiene `do_POST`/`do_PUT`/`do_DELETE`).

```bash
python scripts/explorer.py --rpc http://127.0.0.1:19701 --host 127.0.0.1 --port 8080
# abrir http://127.0.0.1:8080/ : últimos bloques, perfil de red activo
# http://127.0.0.1:8080/block?height=N : detalle de un bloque
# http://127.0.0.1:8080/address?hash160=<hex> : saldo y UTXOs de una dirección
```

Puede correr en una máquina distinta de la del nodo, apuntado a la IP
pública del RPC de ese nodo — aunque, como con el resto de esta sección,
eso específicamente no se verificó entre dos máquinas reales (sección 6).

## 5. Qué se verificó realmente (`scripts/demo_testnet_v1.py`)

Corrida real (no simulada), dos procesos de nodo completamente
independientes — cada uno con su propia wallet, su propio `--chain-store`,
y su propio directorio de trabajo ("operador A" / "operador B") — más un
tercer proceso de explorador, todos sobre sockets TCP reales:

1. Operador A crea su wallet y el genesis único de `testnet-v1`.
2. Operador B recibe el mismo `genesis.json` (copiado byte a byte, nunca
   regenerado) y crea su propia wallet, independiente de la de A.
3. Ambos nodos arrancan, se conectan por P2P real, y el nodo de A reporta
   `network_profile=testnet-v1`.
4. A mina bloques hasta madurar su coinbase.
5. **B converge con A vía P2P** — mismo `tip_height` y mismo `tip_hash`,
   calculados independientemente en cada proceso.
6. A transfiere monedas a B (firma en dos fases, igual que cualquier otra
   wallet de este proyecto), se mina el bloque de confirmación, y **ambos
   nodos — consultados cada uno por separado — coinciden en el saldo
   resultante de B**.
7. **Se reinicia el proceso del nodo de A de verdad** (se termina el
   proceso, se vuelve a lanzar apuntando al mismo `--chain-store`): el
   `tip_height` y el saldo de B, vistos desde A, son exactamente los
   mismos antes y después del reinicio — recuperados de disco y
   re-validados por el camino normal de consenso, no restaurados de una
   copia de memoria.
8. Se conecta el explorador de solo lectura al nodo de B y se confirma que
   sirve el perfil de red correcto y el saldo correcto de B por HTTP.

Corrida real del 2026-12-13, resultado `DEMO PASSED`: genesis
`ba9c397e2407e356f044fe841889097bb716d9f4b9a42a03ecc51dc521c94f75`,
convergencia en altura 12, transferencia de 5 coins confirmada en altura
13 (txid `c22f6a031c626a35746f41a360658df38d8d80477b114ac5e72cbd35f88112e0`),
saldo de B verificado igual en ambos nodos, reinicio de A con
`tip_height=13` idéntico antes y después. Ver
`testnet_v1_run/TEST_RESULTS_transcript.txt` (generado por la corrida,
no versionado) para la transcripción completa. **[DEMOSTRADO]**

## 6. Qué NO se verificó (pendiente)

- **Dos máquinas físicas reales** (IP distinta, NAT, firewall, latencia de
  internet real). Todo lo de la sección 5 corrió en procesos separados
  **en esta misma máquina**, sobre `127.0.0.1` — una limitación explícita
  del entorno de esta sesión, no del diseño del protocolo. Un script listo
  para esa prueba real ya existe (`scripts/cross_machine_test.py` +
  `scripts/compare_cross_machine_results.py`) y se verificó que su lógica
  funciona correctamente como dos procesos en loopback — ver
  `docs/CROSS_MACHINE_TEST_PLAN.md` para qué acceso exacto falta para
  correrlo de verdad. **[PENDIENTE]** la corrida real entre máquinas
  físicas.
- Más de dos operadores independientes a la vez.
- Cualquier medición de rendimiento bajo carga sostenida, o de tiempo de
  sincronización de un nodo nuevo contra una cadena de tamaño realista
  (acá la cadena tiene, a lo sumo, un puñado de bloques).
- El explorador corriendo en una máquina físicamente distinta de la del
  nodo al que apunta (el mecanismo —HTTP contra una URL de RPC— no tiene
  ninguna dependencia de estar en la misma máquina, pero no se probó).
