# Pendiente antes de cualquier uso con fondos reales

Nada en esta lista está escondido en otro documento como si estuviera
resuelto. Si algo no está acá y tampoco está demostrado en
`docs/SECURITY_COMPARISON.md` o `docs/THREAT_MODEL.md`, es un olvido del
autor, no una afirmación implícita de que está cubierto.

## Persistencia de la cadena (parcialmente resuelto)
- `Node(..., chain_store=...)` ahora persiste la cadena activa a disco y la
  re-valida por completo al arrancar (ver `docs/EXCHANGE_INTEGRATION_GUIDE.md`
  sección 1, `tests/test_persistence.py`). Es deliberadamente simple: escribe
  la lista completa de bloques en cada bloque nuevo, sin compactación ni
  formato binario. Para una cadena de millones de bloques esto no escala tal
  cual está — falta un formato incremental/indexado antes de cualquier red
  real de larga duración. **[PENDIENTE]** esa optimización.

## Custodia de claves (parcialmente resuelto)
- `wallet.json` ahora puede guardarse cifrado con passphrase (AES-256-GCM +
  scrypt, vía la librería mantenida `cryptography`) además del formato en
  texto plano original — cifrado es opt-in, no el default, para no romper
  ningún script o wallet existente. Ver `sixcoin/wallet.py`
  (`migrate_to_encrypted`, `Wallet(path, passphrase=...)`) y
  `tests/test_wallet_encryption.py` (10 pruebas: ida y vuelta con
  passphrase correcta, rechazo de passphrase incorrecta, rechazo de
  ciphertext alterado, migración de una wallet existente con respaldo,
  ciclo de respaldo/recuperación, y verificación de que la CLI nunca
  expone la passphrase en argumentos del proceso ni en su salida).
  **[DEMOSTRADO]**
- Sigue faltando: integración con almacenamiento del sistema operativo /
  HSM / billetera de hardware (la passphrase sigue siendo el único
  factor; nada de hardware-backed key storage). **[PENDIENTE]**
- FIDO2/WebAuthn para "cuentas administrativas": no aplica a este
  prototipo porque no existe una capa de servicio custodial con cuentas de
  administrador — es una red peer-to-peer de auto-custodia. Si en el futuro
  se construye una capa de servicio (exchange, custodio), ahí sí aplicaría
  y debería implementarse antes de manejar fondos de terceros.

## Actualizaciones de consenso / gobernanza
- No existe todavía un mecanismo de activación de cambios de consenso
  (equivalente a BIP9/versionbits de Bitcoin). La sección 3 del pedido
  original ("actualizaciones por etapas, redes con versiones mixtas") no
  está implementada: hoy, un cambio en `params.py` simplemente cambia las
  reglas para todo nodo que corra ese código, sin período de activación ni
  señalización.
- Falta mecanizar la regla "ningún cambio puede aumentar la emisión máxima"
  (ver `docs/EMISSION.md` sección 4) como una comprobación de código, no
  solo como documentación.

## Escalabilidad / capa 2
- No se evaluó ni implementó agrupación de transacciones (rollups) ni
  ningún canal de pago tipo Lightning. La pregunta "cómo recupera sus
  fondos un usuario si el operador de capa 2 se desconecta" no tiene
  respuesta porque no existe esa capa.
- No se midió throughput (tx/s), latencia p95, tiempo de sincronización de
  un nodo nuevo, ni crecimiento de almacenamiento — ver sección de pruebas
  pendientes más abajo.

## Infraestructura de publicación real
- `scripts/sbom.py` y `scripts/verify_release.py` demuestran el *mecanismo*
  (SBOM, verificación de hash, verificación de firma GPG si está
  disponible). No existe una infraestructura real de:
  - firmantes de release independientes con aprobación múltiple,
  - distribución de claves públicas de confianza,
  - un proceso de compilación determinista verificado por terceros (Guix,
    reproducible-builds.org).

## Vía poscuántica
- El esquema híbrido (ECDSA + ML-DSA-44) solo se probó en memoria, nunca
  contra fondos ya en una cadena en ejecución. Falta: un procedimiento real
  de migración ("flag day") que indique qué pasa con una dirección que
  nunca adopta el esquema híbrido, y cómo se comunica la ventana de
  migración a los operadores de nodos.
- No se evaluó SLH-DSA como alternativa/respaldo más allá de medir su
  tamaño de firma (ver `docs/TEST_RESULTS.md`).

## Robustez de red hallada al construir la demo de `testnet-v1` (resuelto)
- `cli.py::cmd_node` llamaba `node.connect_peer(host, port)` exactamente una
  vez por cada entrada de `--peers`, al arrancar, sin reintento. Si el nodo
  destino todavía no estaba escuchando en ese instante exacto, el intento
  fallaba en silencio y nunca se repetía — los dos nodos quedaban
  desconectados para siempre, sin ningún error visible salvo `peers=0` en
  `/info`. Esto se reprodujo realmente al construir
  `scripts/demo_testnet_v1.py`: con dos operadores arrancando sus procesos
  casi al mismo tiempo y una sola entrada de peer declarada por lado, el
  operador B nunca sincronizó. El demo de 3 nodos
  (`scripts/demo_three_nodes.py`) declara una malla completa de peers (6
  intentos dirigidos en vez de 2), lo que lo hacía mucho menos propenso a
  sufrir esto en la práctica, pero compartía el mismo defecto de fondo.
  **Corregido**: `P2PNode.connect_with_retry()` (`sixcoin/p2p.py`) reintenta
  con backoff exponencial (arranca en 1s, tope 30s) hasta conectar o hasta
  que el nodo se detiene — `cmd_node` ahora llama a esto en vez de un
  intento único. **[DEMOSTRADO]**: `tests/test_p2p_resilience.py` prueba
  que (a) se recupera si el peer arranca tarde (conecta exitosamente
  incluso si nadie escuchaba al momento del primer intento) y (b) el hilo
  de reintento se detiene al llamar `node.stop()`, sin quedar corriendo en
  segundo plano. La secuenciación manual de arranque en el demo de 2
  operadores (arrancar A, confirmar con `/info`, recién ahí arrancar B) ya
  no es estrictamente necesaria para que la demo converja, pero se mantuvo
  como defensa adicional.
- El handshake `hello` no validaba `NETWORK_MAGIC`: dos nodos de redes
  distintas (p. ej. `local-dev` y `testnet-v1`) podían quedar conectados a
  nivel P2P indefinidamente, gossipeando bloques y transacciones que
  ninguno de los dos podría usar (`NETWORK_MAGIC` ya hace que una firma de
  un perfil sea inválida bajo otro, pero eso no impedía la conexión en sí).
  **Corregido**: `Node._on_hello` (`sixcoin/node.py`) rechaza y cierra la
  conexión inmediatamente si el `network_magic` del `hello` no coincide
  con el propio (un `hello` sin `network_magic` se trata igual que un
  mismatch, sin excepción). **[DEMOSTRADO]**:
  `tests/test_p2p_network_isolation.py` arranca dos procesos reales (no
  simulado — un solo proceso de Python no puede "ser" dos redes distintas
  a la vez, porque el perfil activo es estado global del módulo
  `sixcoin/params.py`) bajo perfiles distintos y confirma que terminan con
  `peers=0` en ambos; se verificó explícitamente con la validación
  deshabilitada que la prueba falla sin la corrección.
- La velocidad de minado real es sensible a qué más está corriendo en la
  misma máquina: `sixcoin/miner.py` es de un solo hilo y ocupa un núcleo de
  CPU al 100% mientras busca un nonce válido. Al construir esta misma demo,
  dos procesos de `pytest` olvidados en segundo plano (de pasos anteriores
  de esta sesión) compitieron por CPU con el nodo que minaba y lo
  ralentizaron varias veces respecto de una máquina ociosa — un bloque que
  debería tardar en promedio ~24 s a `INITIAL_DIFFICULTY_BITS=21` tardó
  40 s en un caso y más de 4 minutos en otro, sin que hubiera ningún bug de
  consenso: el nodo nunca dejó de minar, solo recibió menos ciclos de CPU.
  Calibración limpia (sin otros procesos de CPU compitiendo), con
  `scripts/calibrate_mining.py` (mide `Block.meets_pow()` directamente,
  que incluye recomputar el merkle root y reserializar el header, no solo
  el hash crudo): ~91,600 intentos/s -> `bits=21` (2**21 ≈ 2.1M intentos)
  ≈ 22.9 s/bloque en promedio, en línea con la estimación original de
  `sixcoin/params.py`. El demo original fallaba
  no porque `bits=21` esté mal calibrado, sino porque esperaba en una sola
  llamada HTTP bloqueante con timeout fijo — un patrón fragile ante
  cualquier variación de carga de CPU, real o no. La corrección aplicada
  (`mine_n_blocks()` en `scripts/demo_testnet_v1.py`) dispara el `/mine` en
  un hilo de fondo y sondea `/info` — la misma fuente de verdad que usaría
  cualquier operador o el explorador — en vez de depender de que esa única
  petición HTTP vuelva a tiempo. **[DEMOSTRADO]** (causa raíz identificada
  y corregida; ver `docs/TEST_RESULTS.md`). Sigue **[PENDIENTE]**: minado
  multi-hilo/optimizado (fuera de alcance deliberado de este prototipo, ver
  docstring de `miner.py`) y cualquier garantía de tiempo de bloque bajo
  carga de CPU externa sostenida en un nodo real de `testnet-v1`.
- **Bug real de fondo, más serio que los dos anteriores: el socket del
  lado que llama a `connect()` nunca recupera modo bloqueante.**
  `P2PNode.connect()` usa `socket.create_connection((host, port),
  timeout=5.0)` para la fase de conexión, pero nunca restaura
  `sock.settimeout(None)` una vez conectado. El siguiente `recv()` en
  `Peer._recv_loop` hereda ese timeout de 5 s; si no llega ningún mensaje
  en 5 s (nada excepcional: el handshake `hello` inicial es el único
  mensaje hasta que aparece el primer bloque o transacción), `recv()`
  lanza `socket.timeout` — una subclase de `OSError`, silenciada por el
  `except OSError: pass` de `_recv_loop` — y ese lado se autodesconecta
  con motivo genérico `"connection closed"`. El otro lado ve EOF y también
  se desconecta. Resultado observado realmente al correr
  `scripts/demo_testnet_v1.py`: los dos nodos se conectaban correctamente
  al arrancar (`peers=1` en ambos lados), seguían conectados unos
  segundos, y después caían a `peers=0` en los dos simultáneamente — sin
  ningún error visible salvo esa caída silenciosa — porque a la dificultad
  real de `testnet-v1` (~21-23 s/bloque) nunca llega nada antes de los 5 s.
  `scripts/demo_three_nodes.py` nunca lo sufrió porque a la dificultad de
  `local-dev` (fracciones de segundo por bloque) siempre hay tráfico real
  circulando antes de que se cumplan los 5 s — el bug estaba ahí igual,
  solo que nunca tenía tiempo de manifestarse. Corregido agregando
  `sock.settimeout(None)` inmediatamente después de que `connect()` tiene
  éxito, en `sixcoin/p2p.py::P2PNode.connect`. **[DEMOSTRADO]**: el bug se
  reprodujo de forma aislada y repetible (`tests/test_p2p_sync.py`, que
  falla de forma determinística contra el código sin corregir y pasa con
  la corrección — se verificó explícitamente ambos sentidos con
  `git stash` antes de dejar la corrección aplicada), y la corrección se
  confirmó extremo a extremo con una corrida completa y real de
  `scripts/demo_testnet_v1.py`. Esta es la razón real por la que ninguna
  corrida anterior de esa demo había llegado a convergencia — no una
  cuestión de calibración de dificultad ni de contención de CPU, aunque
  ambas también estaban presentes y se corrigieron por separado.

## Bug real hallado operando mainnet en vivo (2026-12-15, resuelto)
- Dos llamadas RPC `/mine` concurrentes contra el mismo nodo (causadas por
  un timeout de cliente más corto que la búsqueda de PoW real a la
  dificultad vigente, que generaba reintentos solapados) podían construir
  cada una su propio bloque a la misma altura, incluyendo ambas la misma
  transacción pendiente del mempool. `Node._try_accept_block` y
  `Node.mine_blocks` (`sixcoin/node.py`) llamaban a
  `Mempool.remove_confirmed()`/`reject_conflicts_with()` para **cualquier**
  bloque aceptado, sin mirar qué devolvía `accept_block()` — incluido el
  caso `"accepted-side-branch"`, donde el bloque queda registrado como
  válido pero **nunca se aplica** a la cadena activa (empate de trabajo
  acumulado con el bloque que sí ganó). Resultado real, visto en el
  endpoint `/log` del nodo: `accepted tx ... fee=0` seguido de dos líneas
  `mined block ... height=196` para hashes de bloque distintos — la
  transacción del bloque perdedor desaparecía del mempool para siempre sin
  haberse confirmado jamás (sus UTXOs de entrada seguían disponibles, sin
  gastar, porque el bloque perdedor nunca se aplicó — no se perdió ni
  duplicó ningún saldo, solo la transacción en sí).
  **Corregido**: `Node._sync_mempool_after_accept()` (`sixcoin/node.py`)
  reemplaza esas llamadas incondicionales. Para `"duplicate"` y
  `"accepted-side-branch"` no toca el mempool (nada se confirmó de
  verdad). Para `"connected"`/`"reorged"` calcula el punto de bifurcación
  real entre la cadena activa anterior y la nueva, y: (a) remueve del
  mempool las transacciones de todos los bloques que sí quedaron
  conectados (no solo el último, porque un `"reorged"` puede conectar
  varios de una vez), y (b) **reencola en el mempool** las transacciones no-coinbase
  de cualquier bloque que haya quedado desconectado de la cadena activa,
  salvo que ya estén confirmadas de nuevo en la rama ganadora — descartando
  en silencio solo las que ya no sean válidas contra el nuevo estado de
  UTXOs. **[DEMOSTRADO]**:
  `tests/test_mempool_reorg_requeue.py::test_losing_side_branch_does_not_drop_its_tx_from_the_mempool`
  construye dos bloques reales compitiendo por la misma altura (uno sin la
  transacción pendiente, otro con ella), confirma que el segundo queda
  como `"accepted-side-branch"` y que la transacción **sigue en el
  mempool** (no desaparece), y que se confirma de verdad en el siguiente
  bloque minado. Verificado explícitamente en ambos sentidos con
  `git stash` sobre `sixcoin/node.py`: el test falla de forma determinística
  sin la corrección (la transacción queda fuera del mempool) y pasa con
  ella. Sigue **[PENDIENTE]**: la causa que originalmente disparó la
  carrera (dos llamadas `/mine` concurrentes desde el mismo u otro
  proceso) no está impedida a nivel de protocolo — solo se mitigó subiendo
  el timeout de `local_mining/continuous_mine.py` para que no reintente de
  más; un minero externo mal configurado podría seguir disparando la misma
  carrera, aunque ahora ya no pierde transacciones cuando lo hace.

## Quirk conocido y aceptado: el génesis real de mainnet (y todo coinbase desde entonces) lleva `network="sixcoin-local-testnet-1"`, no `"sixcoin-mainnet"` (hallado 2026-12-18, permanente, sin corrección posible)

Ver `docs/SECURITY_AUDIT_2026-12-16.md` hallazgo #21 para la evidencia completa (inspección directa del nodo semilla en vivo, del archivo committeado `network/mainnet_genesis.json`, y prueba en caliente contra `/submit_tx`). Resumen:

- Causa raíz: `Transaction.network: str = params.NETWORK_MAGIC` (`sixcoin/transaction.py`) es un default de dataclass, evaluado una sola vez al importar el módulo -- nunca se vuelve a leer, sin importar cuántas veces se llame después a `apply_network_profile()`. `new_coinbase()` nunca pasa `network=` explícito, así que todo coinbase (incluido el génesis real de mainnet, lanzado 2026-12-15) quedó con el valor que tenía `NETWORK_MAGIC` en el momento de ese primer import: el default de `local-dev`, `"sixcoin-local-testnet-1"`.
- Sin impacto en fondos ni en consenso tal como existe hoy: las transacciones coinbase nunca pasan por el chequeo `tx.network != params.NETWORK_MAGIC` de `verify_transaction` (están explícitamente excluidas), y la cadena real nunca tuvo una sola transacción no-coinbase. El camino de envío real (`wallet.py`) arma `network=` fresco en cada llamada y no está afectado.
- `rust/core/src/tx.rs::new_coinbase` reproduce el mismo comportamiento **a propósito**, con un comentario explícito y una prueba dedicada (`coinbase_txid_matches_network_quirk`) -- cambiarlo ahí o en Python calcularía un hash de coinbase distinto al que ya existe en el disco de la cadena real, lo cual es un fork, no una corrección.
- **No se puede corregir retroactivamente** sin recrear el génesis (prohibido por las reglas de esta auditoría: no reiniciar la cadena ni modificar el bloque génesis) o sin invalidar cada coinbase ya minado. Queda así permanentemente.
- Lo único que se hizo esta sesión: documentar esto en ambos lenguajes con comentarios explícitos, agregar `test_finding21_new_coinbase_always_carries_the_local_dev_network_quirk` del lado Python (Rust ya tenía la suya) para que una "corrección" accidental futura falle un test en vez de romper el consenso en silencio, y completar esta sección (el comentario de Rust ya la citaba, sin contenido correspondiente hasta ahora).
- **Pendiente real, no resuelto:** cualquier documento de preparación institucional o para exchanges que describa cómo re-verificar el génesis de forma independiente debe advertir esto explícitamente -- correr `genesis-init --network-profile mainnet` desde un checkout limpio hoy produce un génesis con `network="sixcoin-mainnet"` (correcto según el perfil, pero no igual al génesis real distribuido), así que **no va a hashear igual** al génesis oficial, y eso por sí solo no debe interpretarse como evidencia de manipulación.

## Pruebas no ejecutadas en esta fase
- Rendimiento bajo carga sostenida con múltiples perfiles de ancho de banda
  de nodo (sección 2 del pedido de escalabilidad). Sigue **[PENDIENTE]**.
- Partición de red con **exactamente 3 nodos** (minoría de 1 contra mayoría
  de 2, reconexión, reorg de 4 bloques) está **[DEMOSTRADO]** en
  `tests/test_p2p_resilience.py::test_partition_then_reconnect_converges_with_conserved_emission`
  — los 3 nodos convergen en el mismo hash de tip, el mismo saldo, y la
  emisión total circulante (suma de todos los UTXOs) coincide exactamente
  con `subsidy_at_height()` sumada hasta la altura final, probando que el
  reorg no perdió ni duplicó monedas.
- Partición **asimétrica de 5 nodos**, unida por un único enlace puente
  (`m1-m2-m3` mayoritario y `n1-n2` minoritario, conectados solo por
  `n1→m1`), con el puente cortado, cada lado minando su propia rama, y el
  puente restaurado, también está **[DEMOSTRADO]** en
  `tests/test_p2p_resilience.py::test_asymmetric_five_node_partition_heals_through_a_single_bridge`
  — los 5 nodos convergen igual, con los mismos chequeos de saldo y
  conservación de emisión. Sigue **[PENDIENTE]**: particiones con más de
  dos grupos simultáneos, y particiones sostenidas por tiempos largos con
  tráfico real de transacciones concurrente.
- Reorganización adversarial coordinada (minería egoísta / doble gasto
  cronometrado) está **[DEMOSTRADO]** en
  `tests/test_adversarial_reorg.py::test_attacker_reorgs_away_a_shallow_deposit_via_real_p2p_reveal`
  — a diferencia de
  `tests/test_exchange_integration.py::test_reorg_can_remove_a_shallow_deposit`
  (que arma la rama competidora llamando directamente a un solo objeto
  `Blockchain`), este test usa dos objetos `Node` P2P reales: el atacante
  confirma públicamente un depósito a 1 confirmación mientras ya tenía
  preparada, en secreto, una rama más larga desde el mismo punto de
  bifurcación que gasta el mismo UTXO hacia una dirección propia; al
  revelar solo el hash del nuevo tip vía `inv_block`, el nodo de la
  "casa de cambio" lo pide, descubre que es huérfano, y camina la cadena
  hacia atrás bloque por bloque (el mismo mecanismo que resuelve un bloque
  tardío cualquiera) hasta reorganizarse sobre la rama del atacante. El
  mismo test confirma, a continuación, que un segundo depósito honesto
  confirmado a 3 bloques de profundidad —ya sin ventaja privada que el
  atacante pueda ejercer— no se ve afectado: el riesgo es específico a
  confirmar antes de superar la ventaja privada real de un atacante, no
  una afirmación general de que las confirmaciones no sirven. Sigue
  **[PENDIENTE]**: minería egoísta sostenida contra un atacante con poder
  de cómputo medido explícitamente como fracción del total de la red (acá
  el "poder" del atacante es simplemente "tuvo 2 bloques preparados de
  antemano", no una tasa de hash relativa).
- Fuzzing del parser de mensajes P2P y del parser JSON de
  transacciones/bloques está **[DEMOSTRADO]** en
  `tests/test_fuzz_parsers.py` (datos aleatorios con semillas fijas de
  `random.Random`, sin agregar `hypothesis` como dependencia nueva) —
  encontró un bug real: `json.loads()` es de descenso recursivo y lanza
  `RecursionError` (no `json.JSONDecodeError`) ante JSON profundamente
  anidado bien por debajo de `MAX_MESSAGE_BYTES`, lo que mataba el hilo
  `_recv_loop` de ese peer con una traza no capturada en
  `sixcoin/p2p.py::Peer._recv_loop`. Corregido agregando
  `except RecursionError: continue` junto a la excepción ya existente;
  verificado reproduciendo el bug de forma aislada antes y después de la
  corrección, y confirmando que el test de regresión falla sin ella.
- Mecanizar como test la regla "ningún cambio puede aumentar la emisión
  máxima de un perfil de red ya existente" está **[DEMOSTRADO]** en
  `tests/test_emission_immutability.py` — fija como constantes exactas los
  parámetros (`network_magic`, `initial_subsidy`, `halving_interval`,
  `address_version_byte`) y el suministro total de cada perfil existente
  (`local-dev`, `testnet-v1`), y lo cruza además contra la función viva
  `subsidy_at_height()`, no solo contra el diccionario estático — un
  cambio accidental en `sixcoin/params.py::NETWORK_PROFILES` para un
  perfil ya existente ahora rompe la suite en vez de pasar en silencio.
- Cualquier medición de descentralización real (solo tiene sentido con
  operadores independientes en una red pública).

## Auditoría
- Ninguna auditoría de seguridad externa se realizó sobre este código. Todo
  lo marcado "[DEMOSTRADO]" en los otros documentos significa "un test de
  este repositorio lo verificó", no "una tercera parte independiente lo
  revisó".
