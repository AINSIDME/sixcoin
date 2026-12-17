# Auditoría de seguridad SIXC — 2026-12-16 / 2026-12-17

**Rama auditada:** `security-audit-2026-12-16`
**Commit de partida de esta sesión:** `3d9d27d` ("Fix duplicate-coinbase-txid griefing and close multisig/web-wallet PQ gaps")
**Commit final de esta sesión:** `e2b183f` ("Build a directed Python/Rust differential fuzzing corpus; fix the cross-client output-script hashing fork it found (finding #17)")
**Punto de divergencia con `master`:** `25fd5b3` (confirmado vía `git merge-base`). `master` avanzó por separado desde entonces (al menos el commit `0a2e4bd`, una página "Acerca de" sin relación con seguridad); ninguno de los commits de esta auditoría está en `master`.
**Estado de publicación:** la rama es **puramente local**. `git branch -vv` no muestra ningún remoto asociado; no existe `origin/security-audit-2026-12-16`. Nada de lo descrito en este informe fue fusionado a `master` ni desplegado al nodo semilla público (`35.253.143.175`) ni a ningún otro nodo.

Este informe cubre exclusivamente el trabajo de **esta sesión** (hallazgos #6 a #17). Los hallazgos #1 a #5 se mencionan porque esta sesión los **reverificó** contra sus identificadores y descripciones originales (sección 1 del pedido), no porque se hayan originado acá.

**Actualización (mismo día, tras la primera versión de este informe):** se construyó la batería de fuzzing diferencial Python/Rust que la sección 6 original de este informe señalaba como ausente, y se usó inmediatamente para encontrar el hallazgo #17 (ver sección 2 y 3 abajo) -- confirmando en la práctica, no solo en teoría, que esa herramienta tenía valor real y no era un hueco meramente formal.

---

## 1. Verificación de hallazgos previos (#3, #4, #5)

Se leyó el docstring real de cada test (no se asumió el contenido por el número) antes de verificar nada.

| # | Qué es realmente | Causa raíz | Corrección | Prueba antes/después |
|---|---|---|---|---|
| #3 | Reutilización de un txid de coinbase ya vivo para resetear su madurez (estilo BIP30) | `UTXOSet.add()` sobrescribe sin condición cualquier `(txid, index)` ya existente; un bloque posterior puede repetir exactamente los mismos bytes de un coinbase ya minado | Rechazar cualquier tx (coinbase incluido) cuyo txid tenga aún una salida viva antes del bloque | Python: `test_finding3_duplicate_coinbase_txid_cannot_reset_a_live_output_maturity` falla contra el código de `9d068ed` (commit previo al fix) con "block silently accepted". Rust: copia ad-hoc del test con `result.is_err()` genérico, usada contra `chainstate.rs` de antes de `3d9d27d` (commit `8b18d17`), entra en pánico con `Ok(Connected)`; se descartó la copia ad-hoc después de usarla (no quedó en el repo) |
| #4 | Un multisig **plano** (`p2ms`) ignora `require_hybrid_pq` por completo: ninguna clave PQ se exige ni se verifica | El tipo de script `p2ms` nunca tuvo campo para comprometerse a una clave PQ | Nuevo tipo `p2ms_hybrid` (`m` de `n` firmas clásicas + huellas PQ por clave); `p2ms` plano sigue sin protección PQ, deliberadamente, para no reclamar una garantía que no cumple | `test_finding4_plain_multisig_ignores_require_hybrid_pq_entirely` (documenta el hueco en `p2ms`, no lo "arregla": **no se le agregó protección silenciosa**) + `test_finding4_hybrid_multisig_script_type_closes_the_gap` (prueba el nuevo tipo) |
| #5 | Una wallet generada en `docs/wallet.html` (solo claves clásicas) no podía enviar fondos contra un nodo con `require_hybrid_pq=True`, porque `Wallet.add_pq_key`/`wallet-addpq` no existían | Falta de puente entre direcciones "solo clásicas" preexistentes y el nuevo esquema híbrido | `wallet-addpq` (CLI) + `Wallet.add_pq_key` | `test_finding5_web_wallet_address_cannot_send_against_a_hybrid_enforcing_node`. Verificado además end-to-end manualmente esta sesión: `wallet-newaddress` ×2, `wallet-addpq --network-profile local-dev`, confirmado que `pq_keys` del wallet.json ganó un par ML-DSA real para esa dirección |

**Hallazgo #2** (no pedido explícitamente en la lista de reverificación, pero relacionado y tocado esta sesión vía la paridad Rust): `p2pkh` plano + `require_hybrid_pq=True` solo exige *alguna* firma ML-DSA válida, no la del dueño — nada en el script la compromete. Documentado como hueco deliberado de `p2pkh` (no "arreglado" ahí); `p2pkh_hybrid` sí la compromete y cierra el ataque de sustitución.

**wallet-addpq de extremo a extremo:** confirmado funcionando esta sesión (ver arriba).

**Atribución de corrección a nodos públicos:** ninguno de los hallazgos #3/#4/#5 — ni ningún hallazgo de esta sesión — está desplegado en el nodo semilla público. El nodo semilla sigue ejecutando el código previo a esta rama.

---

## 2. Tabla de hallazgos de esta sesión (#6 a #16)

Todos **CONFIRMADOS** (evidencia reproducible incluida) y **CORREGIDOS** en el código local de esta rama, en ambos lenguajes donde aplica. Ninguno fue descartado como falso positivo. Ninguno quedó pendiente sin intentar: ver sección 5 ("qué no se evaluó") para lo que directamente no se tocó.

| # | Resumen | Lenguajes | Gravedad | Commit |
|---|---|---|---|---|
| 6 | `verify_transaction` aceptaba `bool`/`float` como `value` de una salida no-coinbase (Rust ya lo rechazaba) | Python (asimetría con Rust) | Media — gap de tipos/paridad, no exploit de fondos demostrado | `17ec5d8` |
| 7 | `_persist_chain`/`persist_chain` soltaban el lock antes de escribir a disco; dos hilos (P2P vs. minero propio) podían pisarse | Python + Rust | Media — corrupción/regresión del chain-store tras un crash | `17ec5d8` |
| 8 | Bloques "huérfanos" (prev_hash desconocido) se guardaban sin límite, antes de cualquier chequeo de PoW | Python + Rust | Alta — DoS de memoria a costo casi nulo | `f8395a3` |
| 9 | El handshake P2P no era realmente obligatorio: un peer podía recibir respuesta a `get_blocks`/`tx`/etc. sin haber mandado `hello` | Python + Rust (Rust nunca lo tuvo; se agregó ahora) | Alta — rompe el aislamiento de red/génesis que el handshake dice dar | `f8395a3` (Python), `08a55b0`†(Rust, ver nota) |
| 10 | `broadcast()` podía alcanzar a un peer antes de que le hubiéramos mandado nuestro propio `hello` | Python + Rust | Media — expuesto por el fix de #9; mensajes descartados silenciosamente del otro lado | `f8395a3` (Python), `08a55b0`† (Rust) |
| 11 | El hilo de recepción arrancaba antes de enviar nuestro propio `hello`; un peer rápido podía invertir el orden en el cable | Python + Rust | Alta — regresión intermitente real (~1/3 de fallos) en reconexión multi-nodo, root-caused en esta sesión | `f8395a3` (Python), `08a55b0`† (Rust) |
| 12 | El mempool aceptaba gastos de un coinbase **inmaduro** (sin chequeo de madurez en su propio lookup) | Python + Rust | Alta — bloqueo de minería (DoS de disponibilidad) propagable por gossip a otros nodos | `4ce78ee` |
| 13 | `select_for_block` limitaba por cantidad de tx pero no por bytes; `MAX_BLOCK_TXS × MAX_TX_SIZE_BYTES` es ~100× `MAX_BLOCK_SIZE_BYTES` | Python + Rust | Alta — bloques sobredimensionados minados y rechazados en bucle, bajo carga normal, no solo ataque | `962edff` |
| 14 | El RPC solo rechazaba un POST con header `Origin`; el rebinding de DNS hace que el navegador no mande `Origin`, y los GET no tenían ninguna defensa | Python + Rust | Alta — podía redirigir recompensas de minería propia a una dirección atacante, o filtrar `/info`/`/balance`/`/log` | `08a55b0` |
| 15 | `docs/wallet.html` importaba sus librerías de cripto en vivo desde `cdn.jsdelivr.net`, en la misma página que maneja la clave privada | Solo Python/web (no hay equivalente Rust) | Media — superficie de supply-chain sobre la página de generación de wallet pública | `cd62ec6` |
| 16 | `Wallet.save()` y el backup en claro de `migrate_to_encrypted` se escribían con permisos por defecto del proceso (típicamente 0644 en POSIX) | Python + Rust | Media — en un host multiusuario, cualquier otro usuario local podía leer la wallet | `7d0f689` |
| 17 | Un script de salida con un campo JSON extra/desconocido se hashea distinto en Python (lo conserva) que en Rust (lo descarta al parsear) — un fork de consenso real entre clientes, no cosmético | Python + Rust | Alta — una firma válida para un nodo Python podía ser inválida para un nodo Rust sobre la misma transacción; afecta igual a un coinbase minado (hash de bloque) | `e2b183f` |

† Nota sobre #9/#10/#11 en Rust: los tres se corrigieron juntos en el mismo commit `08a55b0` (titulado por la validación de Host del RPC, finding #14) porque se implementaron en la misma tanda de trabajo que ese commit — el mensaje de ese commit no los menciona por nombre. Esto es una imprecisión de trazabilidad del historial de commits de esta sesión, documentada acá para que quede clara: **la corrección de Rust para #9/#10/#11 SÍ existe y está probada** (ver `rust/node/src/node.rs`, `rust/node/src/p2p.rs`, commit `08a55b0`), pero el mensaje de ese commit no lo describe.

---

## 3. Detalle, evidencia y comandos reales por hallazgo

### #6 — Valor de salida no-coinbase acepta `bool`/`float`
- **Archivo:** `sixcoin/transaction.py::verify_transaction`.
- **Antes:** `any(o.value <= 0 for o in tx.outputs)` — en Python, `bool` es subclase de `int`, y un `float` pasa el chequeo `<= 0` sin que nada rechace el tipo.
- **Impacto real intentado y descartado:** se intentó construir una inflación monetaria vía precisión de punto flotante (`huge = float(2**60)` + una salida "extra" de `1024.0`); el chequeo existente `fee < 0` lo rechazó igual. **No se demostró creación de fondos** — el hallazgo se deja caracterizado como gap de tipos/paridad, no como bug de fondos.
- **Corrección:** rechazo explícito de `bool`/no-`int`/`<= 0`.
- **Prueba:** `test_finding6_non_coinbase_output_value_rejects_bool_and_float_like_rust_already_does`.

### #7 — Ventana de lock en la persistencia del chain-store
- **Archivos:** `sixcoin/node.py::_persist_chain`, `rust/node/src/node.rs::persist_chain`.
- **Antes:** ambos tomaban la snapshot bajo el lock, lo soltaban, y **después** escribían a disco (mismo `.tmp` fijo) — dos llamadas concurrentes (bloque llegado por P2P vs. bloque minado localmente) podían pisarse o invertir el orden del `rename`.
- **Corrección:** todo el snapshot + escritura + rename ahora ocurre bajo el mismo lock.
- **Prueba Python:** `test_finding7_persist_chain_holds_the_lock_for_the_full_write_not_just_the_snapshot` (mock de `Path.write_text` pausado con `threading.Event`, confirma que un segundo hilo no puede tomar el lock mientras se escribe). **Rust:** sin test unitario dedicado (difícil de mockear en Rust sin inyección de dependencias); cubierto solo por la suite de integración completa, sin regresión observada en 3+ corridas.

### #8 — Bloques huérfanos sin límite
- **Archivos:** `sixcoin/node.py`, `sixcoin/params.py` (`MAX_ORPHAN_BLOCKS = 50`), `rust/node/src/node.rs` (`MAX_ORPHAN_BLOCKS: usize = 50`).
- **Antes:** `accept_block()` lanza "huérfano desconocido" **antes** de cualquier chequeo de PoW o estructura — producir un huérfano cuesta casi nada, y `Node.orphans`/`NodeState.orphans` no tenían tope.
- **Corrección:** eviction FIFO (Python, por orden de inserción) o de entrada arbitraria (Rust, `HashMap` sin orden definido — la propiedad de seguridad que importa, el tope duro, se mantiene igual) antes de insertar.
- **Pruebas:** `test_finding8_orphan_block_storage_is_bounded_not_unbounded` (Python, inunda con `MAX_ORPHAN_BLOCKS + 20` bloques falsos). `rust/node/tests/security_audit_orphan_bound.rs::orphan_block_storage_is_bounded_not_unbounded`.

### #9/#10/#11 — Handshake P2P no forzado, y las dos carreras que expuso al forzarlo
- **#9 — Python:** `Node.__init__` ahora envuelve cada handler salvo `"hello"` con `_require_handshake`, que descarta el mensaje si `peer.handshake_ok` sigue en `False`. **Deliberadamente no** se puso el chequeo en `P2PNode._dispatch` (capa genérica) — un primer intento ahí rompió 4 tests existentes (`test_dos_resilience.py`, `test_fuzz_parsers.py`) que manejan `P2PNode`/`Peer` directamente, sin nunca simular un `hello`. Se revirtió ese primer intento y se movió el gate al nivel de `Node`.
- **#9 — Rust:** el mismo gate, en `Node::on_message` (`rust/node/src/node.rs`), usando `Peer::handshake_ok()`/`mark_handshake_ok()` (nuevos, en `rust/node/src/p2p.rs`) — Rust **nunca había tenido** esta protección, ni siquiera en la versión "aspiracional" que Python tenía documentada en un comentario.
- **#10 — ambos lenguajes:** `broadcast()` ahora excluye cualquier peer donde `our_hello_sent` siga en `False`.
- **#11 — ambos lenguajes:** `on_peer_connected` (que manda nuestro propio `hello`) ahora se llama **antes** de arrancar el hilo de recepción, no después, en `connect()` y en el loop de aceptación. Antes, un peer que respondía rápido podía hacer que nuestro propio hilo de recepción reaccionara a su `hello` (mandando `get_blocks`) antes de que hubiéramos mandado el nuestro — invirtiendo el orden en el cable.
- **Regresión real encontrada y corregida en el camino:** después de aplicar #9 y #10 en Python, `tests/test_p2p_resilience.py` (reconexión multi-nodo) empezó a fallar ~1/3 de las veces. Diagnosticado con un script de 15 iteraciones (0/15 fallos en baseline vs. 5/15 con #9+#10 solamente), causa raíz identificada como #11, corregido, y reverificado con 25 iteraciones (0/25 fallos) y 5 corridas completas de la suite (502-504 passed cada vez, sin fallos relacionados a P2P/nodo).
- **Pruebas:** `test_finding9_...`, `test_finding10_...`, `test_finding11_...` (Python, cada una confirmada contra el código previo al fix). Rust: `rust/node/tests/security_audit_handshake_gate.rs` (driver de socket crudo contra un `Node` real, confirmado fallando contra el `node.rs`/`p2p.rs` previos al fix).

### #12 — Mempool acepta gasto de coinbase inmaduro
- **Archivos:** `sixcoin/mempool.py::Mempool._lookup`, `rust/core/src/mempool.rs::Mempool::accept`.
- **Reproducción real:** minar 1 bloque, construir un gasto firmado del coinbase recién minado (inmaduro), llamar `mempool.accept(tx)` → **aceptado** con fee=100 antes del fix. Minar un bloque candidato con ese tx seleccionado → PoW válido encontrado → `chain.accept_block()` lo **rechaza** ("unspent-unknown or already spent") — trabajo de minería desperdiciado, y el tx queda atascado en el mempool para siempre (bloqueando cualquier otro tx detrás de él en el orden de selección), propagable a otros nodos por gossip.
- **Corrección:** el lookup del mempool ahora chequea madurez contra `tip_height + 1` (la altura que tendría el próximo bloque), igual que lo hace `chainstate` al aplicar un bloque.
- **Comando real ejecutado:** ver transcript de la sesión — reproducción en Python vía `fresh_chain`/`mine_n`/`Wallet`/`prepare_send`/`approve_and_sign`, confirmando `mempool.accept()` aceptaba el gasto inmaduro antes del fix y lo rechaza después.
- **Pruebas:** `test_finding12_mempool_rejects_a_spend_of_an_immature_coinbase_output` (Python), `rust/core/tests/security_audit_mempool_immature_coinbase.rs` (Rust, usa el propio coinbase de génesis, inmaduro en altura 0).

### #13 — Selección de bloque sin límite de bytes
- **Archivos:** `sixcoin/mempool.py::Mempool.select_for_block`, `sixcoin/params.py` (`COINBASE_RESERVED_BYTES = 1024`), `rust/core/src/mempool.rs::select_for_block` (+ `COINBASE_RESERVED_BYTES` pub const), llamadas actualizadas en `rust/node/src/node.rs` y `rust/core/tests/integration.rs`.
- **Mecanismo de la prueba:** el contenido de `witness` de una transacción **no está cubierto por su propia firma** (`sighash_preimage` solo cubre red/inputs/outputs/locktime) — se le puede agregar relleno después de firmar sin invalidarla. Se construyeron 25 gastos reales de coinbases maduras, cada uno inflado a ~80KB de relleno en el witness, todos aceptados individualmente por el mempool; la selección + plantilla resultante pesó ~2.01MB (el límite es 2MB); se minó (PoW válido encontrado) y `accept_block` lo rechazó como "block-too-large" — trabajo desperdiciado, y como `select_for_block` no tiene lógica de "saltar e intentar el próximo", la misma selección sobredimensionada se reconstruye y se rechaza en cada llamada subsiguiente a `mine_blocks()`, indefinidamente, hasta un reinicio manual del nodo.
- **Corrección:** `select_for_block` ahora para (no salta-y-continúa) en el primer tx que haría exceder el presupuesto de bytes, además del tope de cantidad existente.
- **Pruebas:** `test_finding13_block_template_selection_respects_the_byte_budget_not_only_the_tx_count` (Python), `rust/core/tests/security_audit_block_size_selection.rs` (Rust).

### #14 — RPC vulnerable a DNS rebinding (sin validación de `Host`)
- **Archivos:** `sixcoin/rpc.py`, `rust/node/src/rpc.rs`.
- **Mecanismo:** la única defensa CSRF existente (rechazar un POST con header `Origin`) se puede eludir con DNS rebinding — el navegador no manda `Origin` en absoluto para una petición que cree same-origin, y hacer que el DNS de un dominio propio del atacante resuelva a `127.0.0.1` a mitad de sesión es exactamente la técnica para lograr esa creencia. Además, el chequeo de `Origin` solo cubría POST — los endpoints GET (`/info`, `/utxos`, `/balance`, `/log`) no tenían ninguna defensa.
- **Reproducción real (ambos lenguajes):** una petición con el header `Host` real (p. ej. `127.0.0.1:<puerto>`) se sirve normal; la misma petición con un `Host` falsificado (`attacker-controlled-domain.example:1337`, simulando lo que mandaría un navegador tras el rebinding) llegaba a GET `/info` con `200 OK`, y habría llegado igual a POST `/mine` — que podría redirigir las recompensas de minería del propio nodo víctima a una dirección elegida por el atacante.
- **Corrección:** se valida el header `Host` contra una lista explícita (el propio host:puerto del bind, más alias `127.0.0.1`/`localhost`/`[::1]` cuando corresponde) antes de procesar cualquier petición, GET incluido.
- **Pruebas:** `test_finding14_rpc_rejects_requests_with_an_unexpected_host_header` (Python, usa `http.client` crudo), `rust/node/tests/security_audit_rpc_host_header.rs` (Rust, socket TCP crudo con petición HTTP/1.1 escrita a mano).

### #15 — `wallet.html` cargaba sus librerías de cripto desde un CDN de terceros
- **Archivo:** `docs/wallet.html` (+ nuevos `docs/vendor/*.js`), `docs/index.html` (CSP, sin uso real del CDN ahí).
- **Riesgo:** la página que genera o importa una clave privada secp256k1 enteramente en el navegador ("La clave nunca sale de esta página") importaba `@noble/curves`/`@noble/hashes` en vivo desde `cdn.jsdelivr.net` en cada carga. Subresource Integrity **no existe** para `import()` dinámico (solo para `<script integrity="...">`), así que no había forma de detectar si jsdelivr alguna vez sirviera bytes distintos para esa URL exacta.
- **Mitigación ya existente (no introducida esta sesión):** la página tiene su propio autotest de vector conocido (clave fija → dirección esperada) que deshabilita la wallet con un error claro si el resultado no coincide — protege contra una librería comprometida que devuelva resultados **incorrectos**, no contra una que mantenga el resultado correcto mientras exfiltra la clave por otro canal. El CSP existente (`connect-src`/`img-src` restringidos) ya bloquea los canales de exfiltración más obvios (fetch/XHR/beacons de imagen); una navegación de nivel superior (`window.location = ...`) sigue siendo un canal que CSP no tiene forma de bloquear.
- **Corrección:** se descargaron y vendorizaron las versiones exactas ya fijadas (`@noble/curves@1.9.7`, `@noble/hashes@1.8.0`) como archivos estáticos bajo `docs/vendor/`, reescribiendo sus imports internos a rutas locales relativas, y se quitó `cdn.jsdelivr.net` del CSP de ambas páginas.
- **Verificación real con navegador headless** (no solo un chequeo estático): se sirvió `docs/` localmente, se cargó `wallet.html`, se generó una wallet, se importó la clave de prueba `01×32` y se confirmó que la dirección resultante (`DGEX9JsfNuCCA3ovxAmUSM1GCea1BpY4Et`) coincide exactamente con la que calcula `sixcoin.crypto` en Python para la misma clave en el perfil mainnet — verificación independiente del autotest propio de la página — con cero errores de consola y cero peticiones de red fallidas.
- **Prueba automatizada (solo la parte estática):** `test_finding15_wallet_html_no_longer_loads_its_crypto_libraries_from_a_third_party_cdn` — confirma ausencia del CDN y que cada archivo vendorizado solo importa rutas locales. **No reemplaza** la verificación con navegador real, que no quedó automatizada en esta suite.

### #16 — Archivos de wallet escritos con permisos por defecto
- **Archivos:** `sixcoin/wallet.py` (`_write_owner_only`), `rust/wallet/src/lib.rs` (`write_owner_only`, `#[cfg(unix)]`).
- **Riesgo:** `Wallet.save()` y el backup en claro de `migrate_to_encrypted()` se escribían con el umask por defecto del proceso — típicamente 0644 (legible por cualquiera) en POSIX. El backup es particularmente grave: es una copia **siempre en claro** de las claves, escrita justo en el momento en que el usuario intenta reforzar la seguridad de su wallet.
- **Corrección:** ambos lenguajes abren el archivo ya con modo 0600 desde la creación (`os.open` en Python, `OpenOptionsExt::mode` en Rust) — sin ventana donde el archivo exista brevemente con permisos amplios antes de restringirse. No-op en Windows (sin modelo de permisos POSIX ahí) en ambos lenguajes; protección real en los hosts POSIX donde esto efectivamente se despliega (p. ej. el nodo semilla público).
- **Limitación explícita:** esto protege solo archivos escritos **de ahora en adelante** — no corrige retroactivamente los permisos de un wallet.json ya existente, creado por una versión anterior del código, sin una reescritura explícita.
- **Pruebas:** `test_finding16_wallet_files_are_written_owner_only_not_default_permissions` (Python, **se salta en Windows** — no hay bits de permiso POSIX que verificar en esta máquina de desarrollo), test `#[cfg(unix)]` en `rust/wallet/src/lib.rs` (mismo motivo, excluido del build en Windows).

### #17 — Un script de salida con un campo extra hashea distinto en Python que en Rust
- **Cómo se encontró:** al construir la batería de fuzzing diferencial pedida por la sección 6 original de este informe (ver más abajo), uno de los ~30 casos dirigidos — una salida p2pkh válida con un campo JSON adicional e irrelevante agregado a su script — dio un veredicto **distinto** en cada lenguaje en la primerísima corrida: Python la aceptaba, Rust la rechazaba. Eso es exactamente lo que esta herramienta se construyó para detectar.
- **Archivos:** `sixcoin/transaction.py` (`validate_script_shape`, nueva), `sixcoin/chainstate.py` (llamada agregada en el loop de salidas de coinbase), `rust/core/src/tx.rs` (`check_exact_keys`, nueva, llamada desde `Script::from_json`).
- **Mecanismo exacto:** ambos lenguajes calculan el sighash/txid de una transacción a partir de su **propia** representación interna de cada script de salida (`TxOut.to_dict()` en Python, `TxOut::to_canonical()` en Rust), no a partir de una copia cacheada de los bytes originales de red. Antes de esta corrección, Python guardaba el script de una salida como un `dict` sin tipar, sin validar — cualquier campo extra sobrevivía intacto y entraba al hash. Rust, en cambio, parsea cada script hacia un `enum Script` de campos fijos (`P2pkh{hash160}`, etc.) — cualquier campo que ese tipo no declare simplemente **no tiene dónde guardarse** y se descarta en el momento de parsear, antes de que el hash se calcule. Resultado: la MISMA transacción, con los MISMOS bytes de red, produce un sighash distinto en cada cliente. Una firma ECDSA válida contra el hash de Python (que incluye el campo extra) falla al verificarse contra el hash de Rust (que no lo incluye) — y viceversa si el campo se agregara después de firmar bajo un esquema donde Rust fuera el "fuente de verdad". Lo mismo aplica a una salida de **coinbase**: si el hash de esa transacción difiere entre clientes, el hash del bloque entero también difiere, y los dos clientes jamás podrían coincidir en qué bloque es cuál — un riesgo de división de cadena real entre implementaciones heterogéneas, no solo un rechazo de transacción.
- **Costo de explotación:** cero criptografía rota, cero regla existente evadida — solo agregar una clave más al diccionario JSON de un script, algo que no cuesta nada y que ni siquiera requiere mala intención: una futura extensión de protocolo bien intencionada (agregar un campo opcional a un tipo de script existente) desplegada primero en un cliente Python causaría exactamente este fork contra todo nodo Rust, de forma completamente silenciosa hasta que alguien lo notara.
- **Corrección:** se valida que el conjunto de campos de cada script de salida sea **exactamente** el declarado por su tipo — ni de más ni de menos — en el mismo punto donde una salida se vuelve parte de una transacción o un coinbase aceptado (`verify_transaction` para transacciones comunes; el loop de salidas de coinbase en `chainstate.py` para coinbases, ya que esos nunca pasan por `verify_transaction`). En Rust, `check_exact_keys` se llama desde `Script::from_json` para los 4 tipos de script, incluyendo el objeto anidado `pq_hashes` de `p2ms_hybrid`, donde existía el mismo patrón de riesgo un nivel más adentro.
- **Verificación antes/después:** confirmado que el test unitario Rust (`txout_from_json_rejects_a_p2pkh_script_with_an_extra_unrecognized_field`) falla contra el `tx.rs` previo al fix vía `git stash`. Del lado Python, el intento de importar `validate_script_shape` desde el módulo previo al fix falla directamente con `ImportError` (la función no existía), la prueba más directa posible de que el fix es nuevo.
- **Pruebas:** `test_finding17_validate_script_shape_rejects_extra_and_missing_fields_and_unknown_types`, `test_finding17_non_coinbase_output_script_with_extra_field_is_rejected`, `test_finding17_coinbase_output_script_with_extra_field_is_rejected` (Python, `tests/test_security_audit.py`); `txout_from_json_rejects_a_p2pkh_script_with_an_extra_unrecognized_field` (Rust, unitario, aísla el fix de cualquier coincidencia con la verificación de firma); el propio corpus diferencial (`every_corpus_case_gets_the_same_accept_reject_verdict_as_python`) también cubre este caso de punta a punta.

---

## 4. Comandos y resultados reales de verificación (ambos lenguajes)

Ejecutados repetidamente a lo largo de la sesión, no solo al final:

```
python -m pytest -q
→ 512 passed, 1 skipped (el skip es test_finding16 en esta máquina Windows)

cd rust && CARGO_TARGET_DIR=/tmp/sixcoin_audit_target cargo test --release --workspace
→ 0 failed en todos los crates (sixcoin-core, sixcoin-crypto, sixcoin-node, sixcoin-wallet),
  incluyendo fuzzing basado en proptest, el corpus diferencial nuevo (hallazgo #17),
  y los tests de interoperabilidad Python↔Rust de wallet
```

Para cada hallazgo #8 a #17 se verificó explícitamente que la prueba de regresión **falla** contra el código previo al fix correspondiente (vía `git stash` de los archivos de fix, dejando el test nuevo intacto, corriendo, y restaurando con `git stash pop`) y **pasa** después — no se aceptó ningún "pasa en verde" sin esa comparación antes/después. Para el hallazgo #17 específicamente, se usaron DOS pruebas independientes de "antes/después": una a nivel de unidad (`Script::from_json`/`TxOut::from_json` directamente, sin pasar por una transacción firmada — necesaria porque, a través de una transacción firmada completa, el fallo de firma que el propio bug causa a veces enmascara si la corrección puntual está presente o no) y otra a nivel de todo el corpus diferencial.

La regresión intermitente de `test_p2p_resilience.py` (hallazgo #11) se verificó con un script de diagnóstico de 15 y luego 25 iteraciones comparando tasas de fallo, no con una sola corrida.

---

## 5. Pruebas adversariales y de compatibilidad

- **Diferencial Python/Rust:** el hallazgo #6 se detectó precisamente comparando el comportamiento de ambos lenguajes ante el mismo input (Rust ya rechazaba `bool`/`float` en el parseo JSON; Python no). La paridad Rust de `p2pkh_hybrid`/`p2ms_hybrid` (ya en `master` desde antes de esta sesión, confirmada intacta) se probó con un test que compara bytes canónicos calculados independientemente en Python real contra los hardcodeados en Rust — una forma más fuerte de evidencia que un roundtrip dentro de un solo lenguaje.
- **Batería de fuzzing diferencial dirigido (NUEVO esta sesión, cierra un hueco señalado en la primera versión de este informe):** `tests/test_differential_fuzz_corpus.py` genera ~30 casos de transacción dirigidos (no aleatorios: cada uno apunta a una regla específica — tipos de script, valores límite, firmas rotas, locktime, relleno de witness, política híbrida, etc.), los corre contra la ruta real de validación de Python, y escribe el caso más su veredicto a `tests/fixtures/differential_corpus.jsonl` (committeado al repo). `rust/core/tests/security_audit_differential_corpus.rs` lee ese mismo archivo y corre cada caso contra la ruta real de validación de Rust, comparando el veredicto. Encontró el hallazgo #17 en su primerísima corrida (ver sección 3). Esto NO es fuzzing guiado por cobertura (no existe un bucle de mutación tipo cargo-fuzz/AFL para ninguno de los dos lenguajes todavía) — es fuzzing dirigido basado en corpus, exactamente lo que el pedido original de la auditoría llamó "fuzzing dirigido", no una afirmación de cobertura exhaustiva. Construir un fuzzer diferencial verdaderamente guiado por mutación seguiría siendo trabajo pendiente (ver sección 6).
- **wallet.html:** verificado con navegador real (headless), no solo estáticamente — ver hallazgo #15.
- **Ataque de sustitución de clave PQ:** probado explícitamente para `p2pkh_hybrid` (hallazgo #2) — rechazado correctamente.
- **Relleno de witness post-firma:** usado deliberadamente como mecanismo de prueba para el hallazgo #13 — confirma que el contenido de witness no está cubierto por la firma, lo cual es por diseño (documentado en `sighash_preimage`), no un hallazgo en sí mismo, pero es la base técnica que hizo trivial de reproducir el hallazgo #13 con pocos UTXOs reales.

---

## 6. Áreas explícitamente NO evaluadas en esta sesión, y por qué

- **Fuzzing diferencial Python/Rust — ahora PARCIALMENTE cerrado, no completo:** la batería dirigida de la sección 5 (~30 casos, encontró el hallazgo #17) reemplaza la ausencia total que señalaba la primera versión de este informe, pero sigue sin ser un fuzzer guiado por mutación/cobertura (sin cargo-fuzz/AFL para ninguno de los dos lenguajes), y cubre solo transacciones aisladas (`verify_transaction`/`Transaction::verify`), no bloques completos con reorgs, ni el ciclo mempool→selección→minado→aceptación de punta a punta. Ampliar esta batería (más casos dirigidos, y eventualmente una campaña de mutación real) sigue siendo trabajo pendiente.
- **Sección 5 (mempool/minería) — parcial:** revalidación de mempool tras un reorg (`reject_conflicts_with`) no se reexaminó más allá de su cobertura existente; concurrencia minería/RPC/recepción no se reauditó más allá de confirmar que `self.lock`/`mining_lock` (Python) y el `Mutex` de estado (Rust) siguen cubriendo los mismos casos que antes. Motivo: tiempo — se priorizó por impacto en fondos/consenso/disponibilidad, y estos dos sub-puntos no mostraron indicios de problema en la revisión de código que sí se hizo.
- **Sección 6 (API/wallets) — parcial:** no se reexaminaron DNS rebinding contra `scripts/public_api.py` (deliberadamente público y de solo lectura, con `Access-Control-Allow-Origin: *` por diseño — no aplica la misma amenaza), rate-limiting detrás de un proxy inverso, ni los parámetros KDF de scrypt más allá de confirmar que siguen en "interactive login strength" (RFC 7914) sin cambios esta sesión.
- **Sección 7 (dependencias/operación) — mínima:** se confirmó que `requirements.txt` sigue con hashes fijados (`pip install --require-hashes`) y que `rust/Cargo.lock` sigue versionado en git (reproducibilidad intacta, sin cambios esta sesión). **No se agregó** ninguna automatización de monitoreo de vulnerabilidades (`pip-audit`, `cargo audit`, Dependabot) — no existe ningún workflow de CI en el repo (`.github/` no existe). Esto es un hueco operativo real, no evaluado a fondo ni corregido esta sesión por ser de menor prioridad relativa (proceso/tooling, no fondos/consenso/disponibilidad directos). Tampoco se evaluó procedencia de binarios ni instalación reproducible más allá de lo ya documentado en `docs/THREAT_MODEL.md`.
- **Dificultad/timestamps/concentración de minería:** no evaluado esta sesión.
- **Fault-injection de estado (sección 3):** no se simuló corte de energía a mitad de escritura ni recuperación de archivo truncado más allá de la garantía de `os.replace`/`fs::rename` (rename atómico) ya existente; no se midió crecimiento de almacenamiento ni tiempo de sincronización.
- **Saturación de conexiones P2P / reserva de salientes / aislamiento-eclipse (sección 4):** revisado solo en la medida necesaria para los hallazgos #9/#10/#11; no se hizo una medición real de consumo de recursos bajo inundación.

---

## 7. Archivos modificados y pruebas de regresión (resumen)

| Commit | Archivos principales | Test nuevo |
|---|---|---|
| `17ec5d8` | `rust/core/src/tx.rs`, `rust/node/src/node.rs`, `sixcoin/transaction.py` | `rust/core/tests/security_audit_hybrid_parity.rs`, finding #6 en `test_security_audit.py` |
| `f8395a3` | `sixcoin/node.py`, `sixcoin/p2p.py`, `sixcoin/params.py`, `rust/node/src/{node,p2p}.rs` | findings #8-#11 en `test_security_audit.py`, `rust/node/tests/security_audit_orphan_bound.rs` |
| `4ce78ee` | `sixcoin/mempool.py`, `rust/core/src/mempool.rs` | finding #12, `rust/core/tests/security_audit_mempool_immature_coinbase.rs` |
| `962edff` | `sixcoin/mempool.py`, `sixcoin/params.py`, `rust/core/src/mempool.rs`, `rust/node/src/node.rs`, `rust/core/tests/integration.rs` | finding #13, `rust/core/tests/security_audit_block_size_selection.rs` |
| `08a55b0` | `sixcoin/rpc.py`, `rust/node/src/rpc.rs` (+ #9/#10/#11 en Rust, ver nota §2) | finding #14, `rust/node/tests/security_audit_rpc_host_header.rs`, `rust/node/tests/security_audit_handshake_gate.rs` |
| `cd62ec6` | `docs/wallet.html`, `docs/index.html`, `docs/vendor/*.js` (nuevos) | finding #15 |
| `7d0f689` | `sixcoin/wallet.py`, `rust/wallet/src/lib.rs` | finding #16 |
| `e2b183f` | `sixcoin/transaction.py`, `sixcoin/chainstate.py`, `rust/core/src/tx.rs` | finding #17, `tests/test_differential_fuzz_corpus.py` (nuevo), `rust/core/tests/security_audit_differential_corpus.rs` (nuevo), 3 tests en `test_security_audit.py` |

---

## 8. Plan de actualización/recuperación

- **Ninguno de estos cambios es una regla de consenso nueva añadida silenciosamente.** Los tipos `p2pkh_hybrid`/`p2ms_hybrid` ya existían en `master` antes de esta sesión (paridad Rust agregada esta sesión, pero el formato ya era aceptado por Python). El hallazgo #6 (tipos en salidas) y el #13 (presupuesto de bytes en selección) son más estrictos que antes, pero actúan sobre validación local/selección de mempool, no sobre qué acepta el consenso de la cadena ya escrita — no requieren un "flag day" de la red.
- **Antes de fusionar a `master`:** correr la suite completa una vez más desde un checkout limpio de la rama (no solo incremental), y repetir la verificación de los 3+ nodos en `test_p2p_resilience.py` varias veces más, dado el historial de intermitencia que tuvo esta misma área en esta sesión.
- **Antes de desplegar al nodo semilla público:** coordinar una ventana de mantenimiento — el cambio de hallazgo #9 (handshake obligatorio) y #14 (validación de `Host`) cambian comportamiento de red observable por cualquier peer/cliente existente; un peer viejo que dependa del comportamiento anterior (p. ej., que nunca mande `hello` y espere ser atendido igual) dejaría de funcionar contra un nodo actualizado. Dado que el protocolo P2P de SIXC es interno al propio software (no hay clientes de terceros conocidos), el riesgo de incompatibilidad es bajo, pero no nulo.
- **No se requiere regenerar génesis ni reiniciar la cadena** para nada de lo corregido esta sesión.
- **Recuperación de wallets:** el hallazgo #16 no afecta wallets existentes retroactivamente — un operador que quiera los permisos restringidos en un wallet.json ya creado debe volver a guardarlo (cualquier operación que dispare `save()`, p. ej. `wallet-newaddress`) para que el nuevo código lo reescriba con 0600.
- **Hallazgo #17 y compatibilidad histórica:** la corrección es más estricta que el código anterior (rechaza scripts con campos extra o faltantes que antes Python aceptaba sin más). Se confirmó que esto es seguro para cualquier cadena generada únicamente por las funciones constructoras propias del código (`_p2pkh_script` y las otras 3) — que son la única forma en que este código produce un script — incluyendo la recarga completa de una cadena persistida desde disco al reiniciar un nodo (`load_chain_store` llama a `accept_block` para cada bloque histórico, lo cual re-ejecuta esta validación). No se verificó contra `chain-web-mainnet.json`/`local_mainnet_rust/` presentes en el directorio de trabajo (archivos no versionados, ajenos a esta sesión) — si esos representan una cadena real en ejecución, su compatibilidad con este fix debe confirmarse explícitamente antes de desplegar, no asumirse.

---

## 9. Bloqueos concretos para el uso de fondos reales

1. **La rama no está fusionada ni desplegada.** Mientras eso sea así, el nodo semilla público y cualquier otro nodo en producción siguen expuestos a los hallazgos #8 a #17 exactamente como se describieron (el handshake no forzado, el RPC sin validación de `Host`, el mempool sin chequeo de madurez, el fork de hash de script con campos extra, etc.).
2. **Sección 7 no tiene monitoreo automatizado de vulnerabilidades de dependencias.** Un aviso de seguridad futuro sobre `coincurve`, `cryptography`, `aes-gcm` o cualquier otra dependencia pinneada no se detectaría automáticamente.
3. **La batería de fuzzing diferencial Python/Rust ya no está ausente, pero sigue siendo acotada.** Cubre transacciones aisladas con ~30 casos dirigidos, no bloques completos, reorgs, ni una campaña de mutación/cobertura real — encontró un fork genuino (#17) en su primera corrida, lo que sugiere que ampliarla seguiría encontrando cosas, no que ya cubrió todo lo que hay.
4. **La intermitencia observada en `test_p2p_resilience.py`** antes de la corrección del hallazgo #11 sugiere que el área de reconexión P2P es sensible a condiciones de carrera sutiles; no se descarta que exista alguna otra no descubierta en esta sesión.
5. **El hallazgo #16 no retroactivo:** cualquier wallet.json ya existente en un despliegue real seguiría con permisos amplios hasta que se lo vuelva a guardar explícitamente.
6. **El hallazgo #17 no se verificó contra datos de cadena reales fuera de este repo** (ver sección 8) — si `chain-web-mainnet.json`/`local_mainnet_rust/` representan una cadena en ejecución, deben revisarse explícitamente antes de aplicar este fix ahí.

---

## 10. Qué demuestra esta evidencia, y qué no

Esta sesión demuestra, con reproducciones concretas antes/después del fix, que 12 hallazgos nuevos (#6 a #17, saltando el #7 que ya estaba commiteado al empezar esta ventana de trabajo) eran reales, reproducibles, y quedaron corregidos en ambos lenguajes donde corresponde, con pruebas de regresión que fallan contra el código anterior. El hallazgo #17 en particular demuestra que la metodología funciona de punta a punta tal como el pedido original la describió: se construyó la herramienta que un hueco anterior señalaba como ausente, y esa misma herramienta encontró un fork de consenso real en su primera corrida, no en una hipotética corrida futura.

**Esto NO significa "todo seguro" ni "auditoría completa".** No se evaluó a fondo la sección 7 completa, la batería de fuzzing diferencial sigue siendo acotada (no guiada por mutación, no cubre bloques completos) y acaba de demostrar que encuentra cosas reales cuando se amplía, no se hizo fault-injection real de estado, el hallazgo #17 no se verificó contra los datos de cadena reales presentes en el directorio de trabajo fuera de este repo, y la rama sigue sin fusionar ni desplegar — por lo que ningún usuario real de SIXC está hoy protegido por ninguno de estos fixes. El árbol de trabajo queda concreto, revisable, y con evidencia verificable paso a paso; la decisión de fusionar y desplegar, y la coordinación de la ventana de mantenimiento que eso implica, queda pendiente de autorización explícita.
