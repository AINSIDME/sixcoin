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

## Robustez de red hallada al construir la demo de `testnet-v1`
- `cli.py::cmd_node` llama `node.connect_peer(host, port)` exactamente una
  vez por cada entrada de `--peers`, al arrancar, sin reintento. Si el nodo
  destino todavía no está escuchando en ese instante exacto, el intento
  falla en silencio y nunca se repite — los dos nodos quedan desconectados
  para siempre, sin ningún error visible salvo `peers=0` en `/info`. Esto
  se reprodujo realmente al construir `scripts/demo_testnet_v1.py`: con dos
  operadores arrancando sus procesos casi al mismo tiempo y una sola entrada
  de peer declarada por lado, el operador B nunca sincronizó. El demo de 3
  nodos (`scripts/demo_three_nodes.py`) declara una malla completa de peers
  (6 intentos dirigidos en vez de 2), lo que lo hace mucho menos propenso a
  sufrir esto en la práctica, pero comparte el mismo defecto de fondo — no
  está probado que sea inmune, solo que es estadísticamente más redundante.
  La corrección aplicada en la demo de 2 operadores fue de secuenciación
  (arrancar A, confirmar con `/info` que ya escucha, recién ahí arrancar B),
  no un cambio al propio `connect_peer`. **[DEMOSTRADO]** el bug (se
  reprodujo); **[PENDIENTE]** un reintento real con backoff en
  `connect_peer`/`cmd_node`, que es lo que evitaría depender del orden de
  arranque en cualquier red con más de dos nodos reales.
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

## Pruebas no ejecutadas en esta fase
- Rendimiento bajo carga sostenida con múltiples perfiles de ancho de banda
  de nodo (sección 2 del pedido de escalabilidad).
- Partición de red sostenida con más de 3 nodos.
- Reorganizaciones profundas (>2 bloques) o adversariales coordinadas.
- Fuzzing del parser de mensajes P2P y del parser JSON de transacciones/bloques.
- Cualquier medición de descentralización real (solo tiene sentido con
  operadores independientes en una red pública).

## Auditoría
- Ninguna auditoría de seguridad externa se realizó sobre este código. Todo
  lo marcado "[DEMOSTRADO]" en los otros documentos significa "un test de
  este repositorio lo verificó", no "una tercera parte independiente lo
  revisó".
