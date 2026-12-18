# Estado real del proyecto frente a un listado en un exchange

Fecha de esta revisión: **2026-12-13**, actualizada el **2026-12-14** tras la
corrida real entre dos dispositivos físicos, y **actualizada de nuevo el
2026-12-18** tras dos cambios reales desde entonces: el código fuente se
publicó en GitHub (`github.com/AINSIDME/sixcoin`) y se lanzó un mainnet
público real (2026-12-15), con nodo semilla alcanzable por internet y,
ahora, un explorador de bloques público (`docs/explorer.html`). Las dos
secciones afectadas conservan lo que era cierto antes, tachado, para que
quede claro qué cambió y cuándo — no se borra silenciosamente ninguna
afirmación anterior. Estado de cada afirmación marcado
como **[DEMOSTRADO]**, **[ESTIMADO]** o **[PENDIENTE]**, igual que en el
resto de `docs/`.

## 0. Veredicto, antes de los detalles

**Hoy, ni Kraken ni Coinbase aceptarían una solicitud de listado para este
proyecto**, independientemente de cómo se redacte el formulario. Dos de las
condiciones de base que antes faltaban — código fuente público y una red
real — **ya están resueltas** (ver actualización 2026-12-18 arriba); lo que
sigue faltando es: auditoría externa independiente (ninguna ocurrió;
hay una auto-auditoría interna, no es lo mismo — ver
`docs/SECURITY_AUDIT_2026-12-16.md`), una entidad legal, un market maker,
y una red con más operadores independientes que solo el dueño del
proyecto. La sección 4 detalla exactamente qué falta hoy, actualizada.

Esto no significa que el trabajo hecho hasta ahora no sirva: el diseño de
consenso, las pruebas de seguridad y el prototipo de 3 nodos son una base
técnica real. Lo que falta es, en su mayoría, **decisiones y pasos que
están fuera del alcance de lo que un repositorio de código puede resolver
por sí solo** (publicar el código, lanzar una red pública, pagar una
auditoría, constituir una entidad legal).

## 1. Qué existe realmente hoy (inspección del repositorio)

| Campo | Estado real | Tag |
|---|---|---|
| **Nombre** | "SixCoin" — nombre de trabajo usado en el código, commits y documentación. Nunca se registró como marca ni se decidió formalmente como nombre final. | **[PENDIENTE]** decisión de branding |
| **Ticker** | `SIXC`, confirmado por el dueño del proyecto el 2026-12-13 (ver `docs/LISTING_APPLICATION_DRAFT_KRAKEN.md`) — `SIX` ya está tomado por un activo real no relacionado (SIX Network); `SIXC` no aparece en CoinMarketCap ni CoinGecko al 2026-12-13, señal razonable de disponibilidad, no garantía. Falta aún el chequeo específico contra los registros de cada exchange destino y una búsqueda de marca. No está reservado en ningún lado todavía. | **[DEMOSTRADO]** la confirmación del dueño; **[PENDIENTE]** el chequeo de marca/registro por exchange |
| **Suministro máximo** | Tres parametrizaciones **distintas** ahora (ver `docs/EMISSION.md`): `local-dev` (la original, agota en horas), `testnet-v1` (nueva, ≈100,000 monedas, agota en ≈7.6 días — pensada para observar un ciclo de emisión completo en una red real pero todavía solo corrida en esta máquina) y `mainnet` (`HALVING_INTERVAL=210,000`, bloques de 10 min, ≈20,999,999.9769 monedas) — **confirmada por el dueño del proyecto el 2026-12-13 y ya existe en código (`sixcoin/params.py`), fijada por tests (`tests/test_emission_immutability.py`, `tests/test_network_profiles.py`), pero nunca ejecutada como código de consenso a esa escala ni con un bloque génesis creado.** | **[DEMOSTRADO]** la decisión y su existencia en código; **[ESTIMADO]** la cifra proyectada a escala real; **[PENDIENTE]** `INITIAL_DIFFICULTY_BITS` (placeholder) y la creación del génesis |
| **Calendario de emisión** | La función `subsidy_at_height()` es determinista y está probada en sus límites bajo los cuatro perfiles (`tests/test_emission.py`, `tests/test_network_profiles.py`). El *calendario en años* usa los parámetros de `mainnet` ya confirmados (ver fila anterior). | **[DEMOSTRADO]** el mecanismo y el calendario con los parámetros confirmados; **[PENDIENTE]** la creación real del génesis |
| **Código fuente** | **Publicado en GitHub** (`github.com/AINSIDME/sixcoin`), público, con URL abierta que cualquier exchange o auditor externo puede abrir hoy. ~~Existe, en este equipo, en un repositorio Git local. No está publicado en GitHub ni en ningún host público — no hay URL que un exchange o un auditor externo pueda abrir.~~ *(cierto el 2026-12-13/14, ya no)* | **[DEMOSTRADO]** publicación pública |
| **Red** | **Mainnet público lanzado el 2026-12-15**, con un nodo semilla alcanzable por internet (`35.253.143.175`), corriendo de forma continua. Sigue siendo, en la práctica, un único operador real (el dueño del proyecto) — nada en el protocolo lo impide, pero no hay evidencia todavía de un segundo operador independiente conectado. ~~Dos redes locales distintas... Sigue sin existir ninguna red alcanzable desde fuera de una LAN... ni ninguna mainnet.~~ *(cierto el 2026-12-13/14, ya no — ver `docs/CROSS_MACHINE_TEST_PLAN.md` para el historial de las corridas LAN que precedieron al mainnet)* | **[DEMOSTRADO]** red pública alcanzable por internet, mainnet lanzado; **[PENDIENTE]** más de un operador independiente real, verificado |
| **Explorador de bloques** | **Publicado y alcanzable públicamente**: `docs/explorer.html` (`https://sixc.org/explorer.html`), desplegado el 2026-12-17/18, de solo lectura (sin ningún endpoint de escritura — verificado por inspección en `tests/test_block_explorer_api.py` y por confirmación directa en navegador real). El `scripts/explorer.py` original (de solo lectura también, ver `tests/test_explorer.py`) sigue existiendo pero no es el que está público — ese sigue sin desplegarse como servicio aparte. | **[DEMOSTRADO]** explorador público desplegado y funcionando |
| **Billetera** | CLI funcional con firma en dos fases (revisión humana antes de firmar — ver `sixcoin/wallet.py`), probada en `tests/test_wallet_security.py`. Ahora puede cifrarse en reposo con passphrase (AES-256-GCM + scrypt, vía la librería mantenida `cryptography`), con migración/respaldo/recuperación probados (`tests/test_wallet_encryption.py`) — el cifrado es opcional, no el default. Sin versión gráfica ni móvil, sin HSM. | **[DEMOSTRADO]** firma y cifrado opcional; **[PENDIENTE]** HSM/hardware wallet, UI |
| **Auditorías** | Ninguna auditoría de seguridad **externa** se realizó. Al 2026-12-13, las pruebas automatizadas (484 tests) eran del propio autor del código. **Actualización 2026-12-17:** una auto-auditoría interna (no independiente, no un sustituto de una externa) encontró y corrigió 20 hallazgos reales, incluido uno **crítico** (robo de fondos directo vía un umbral multisig fuera de rango) — ver `docs/SECURITY_AUDIT_2026-12-16.md`. Esos 20 fixes existen en una rama local y **no están desplegados** en el mainnet público ya lanzado: el nodo semilla público sigue corriendo el código anterior a esa auditoría. | **[PENDIENTE]** auditoría externa — requisito explícito de Coinbase, fuertemente recomendado por Kraken; **[DEMOSTRADO]** auto-auditoría interna con hallazgos reales, aún sin desplegar |

Pruebas automatizadas al 2026-12-13: **484/484 pasan** (`pytest tests/`,
reproducida además en un virtualenv limpio con instalación hash-locked) —
81 pruebas distintas más 403 variantes parametrizadas de
fuzzing con semillas fijas (`random.Random`, sin agregar dependencias
nuevas) sobre el parser de transacciones/bloques y el parser de mensajes
P2P, que encontraron y verificaron la corrección de un `RecursionError` no
capturado ante JSON profundamente anidado
(`tests/test_fuzz_parsers.py`). Incluye además integración para exchanges
(`tests/test_exchange_integration.py`), un escenario adversarial de doble
gasto vía reorg coordinada sobre P2P real
(`tests/test_adversarial_reorg.py`), reintento de conexión P2P,
validación de `NETWORK_MAGIC` y partición de red con 3 y 5 nodos
(`tests/test_p2p_resilience.py`), inmutabilidad de los parámetros de
emisión de cada perfil ya existente (`tests/test_emission_immutability.py`),
persistencia de cadena (`tests/test_persistence.py`), perfiles de red
(`tests/test_network_profiles.py`), wallet cifrada
(`tests/test_wallet_encryption.py`), el explorador de solo lectura
(`tests/test_explorer.py`), y cuatro reglas de consenso que antes solo se
ejercitaban indirectamente -- timestamp inválido (pasado y futuro) y
bloque/cantidad de transacciones excesiva (`tests/test_consensus.py`).
**Al 2026-12-18 la suite creció a 534 passed / 1 skipped**, tras una
sesión de auditoría de seguridad separada que agregó 20 hallazgos nuevos
y sus pruebas de regresión — ver `docs/SECURITY_AUDIT_2026-12-16.md` y
`docs/RISK_REGISTER.md` para ese trabajo; esos 20 hallazgos **no están
desplegados** en el mainnet público ya lanzado, ver la fila "Auditorías"
arriba. Ver `docs/TEST_RESULTS.md` para el detalle histórico (desactualizado
al 2026-12-13, no se regeneró esta sesión),
`docs/EXCHANGE_INTEGRATION_GUIDE.md` y `docs/TESTNET_V1_GUIDE.md` para las
pruebas nuevas, y `docs/INDEPENDENT_REVIEW_CHECKLIST.md` para un punto de
entrada único organizado por área (custodia de claves, consenso y
emisión, depósitos/retiros, liquidez) pensado para un revisor externo.

## 2. Requisitos oficiales vigentes (verificados hoy, 2026-12-13)

### Kraken — fuente oficial: [kraken.com/get-listed](https://www.kraken.com/get-listed)

- Proceso: un formulario único ("Asset Listing Application Form", vía
  `kraken.com/listings/apply`, que redirige a un portal de Jira Service
  Management que requiere login — no se pudieron leer los campos exactos
  del formulario, solo las categorías que la página pública describe).
- Categorías que pide cubrir: proyecto y misión, especificaciones
  técnicas, tokenomics, equipo, dirección de contrato, métricas on-chain,
  roadmap, enlaces a auditorías de seguridad, detalles de TGE si aplica.
- **Sin costo.** Kraken declara explícitamente que nunca cobra por listar
  ni ofrece una vía paga más rápida.
- **Acepta solicitudes pre-TGE** ("Yes – we accept applications pre-TGE"),
  pero la aprobación queda condicionada a que el contrato final coincida
  con la versión revisada y cumpla estándares de seguridad/liquidez
  "listos para lanzar".
- Requiere cadenas con "nodos confiables, exploradores establecidos y
  endpoints RPC seguros" — cadenas no soportadas o novedosas "agregan
  tiempo de ingeniería". No exige explícitamente un número de auditorías
  ni un market cap mínimo; evalúa "perfil del activo" (market cap,
  liquidez, distribución), encaje de mercado, robustez técnica/seguridad,
  postura regulatoria, y comunidad — "ningún factor es decisivo por sí
  solo" (texto de la página).
- Tiempos: confirmación de solicitud completa ≈2 semanas; de aprobación a
  trading ≈2–6 semanas (más para cadenas no-EVM, como esta).
- Kraken no provee market making: el proyecto debe conseguir un market
  maker propio.
- Si se lista en el EEE: exige un whitepaper conforme a MiCA, presentado a
  un regulador nacional al menos 20 días hábiles antes del listado.

### Coinbase — intento de verificación oficial: **bloqueado**

Se intentó leer directamente la guía oficial de Coinbase
("A Guide to the Digital Asset Listing Process at Coinbase",
`coinbase.com/blog/...`) y cinco URLs oficiales alternativas
(`coinbase.com/asset-hub`, `help.coinbase.com`, etc.). **Las seis
devolvieron HTTP 403 (bloqueo a fetch automatizado), no se pudo leer
ninguna directamente.** Lo que sigue proviene de búsquedas web sobre esas
mismas páginas oficiales (citadas por medios de noticias cripto), **no de
la página de Coinbase leída directamente** — tratar como **[ESTIMADO]**,
no como [DEMOSTRADO], hasta que alguien la abra manualmente desde un
navegador:

- Cuestionario en línea que cubre: whitepaper, antecedentes del equipo,
  tokenomics, **enlaces al código fuente**, exploradores de bloques, y
  **auditorías de terceros**.
- Código fuente privado (o no verificable públicamente) es señalado como
  causa frecuente de demoras importantes — los revisores no pueden
  analizar el comportamiento del activo sin acceso al código.
- Para tokens complejos, Coinbase indica preferencia por una **auditoría
  externa de una firma reconocida**, que cubra tanto vulnerabilidades de
  contrato como lógica de negocio.
- Integración técnica: Coinbase popularizó el estándar abierto **Rosetta**
  (renombrado "Mesh") para integrar blockchains — una implementación corre
  en un contenedor Docker con un nodo de la cadena *dentro del mismo
  contenedor* (no se permite depender de un nodo externo), exponiendo una
  Data API (lectura) y una Construction API (construcción/envío de
  transacciones). No se pudo confirmar si Rosetta/Mesh es hoy un requisito
  obligatorio o solo una opción de integración — **[PENDIENTE]** de
  verificar directamente en la documentación oficial.
- Proceso declarado como gratuito y "basado en mérito"; tiempos reportados
  de horas a varios meses según complejidad.

Fuentes: [Kraken — Get listed](https://www.kraken.com/get-listed) ·
[Coinbase blog post sobre el proceso (citado por terceros, no leído
directamente)](https://www.coinbase.com/blog/A-Guide-to-the-Digital-Asset-Listing-Process-at-Coinbase) ·
[rosetta-ethereum (Coinbase)](https://pkg.go.dev/github.com/coinbase/rosetta-ethereum) ·
[Coinbase: Securing an ERC-20 token for launch](https://www.coinbase.com/blog/securing-an-erc-20-token-for-launch-on-coinbase)

## 3. Exchange elegido: **Kraken**

Por tres motivos concretos, no por preferencia:

1. Es el único de los dos cuyos requisitos se pudieron verificar
   directamente contra la fuente oficial (Coinbase bloqueó el acceso
   automatizado a sus páginas).
2. Acepta explícitamente solicitudes **pre-TGE** (antes de que el activo
   tenga distribución/mercado real) — más compatible con el estado actual
   del proyecto que lo que se pudo verificar de Coinbase.
3. No exige una auditoría externa como condición explícita de la página
   pública (aunque sí la valora); Coinbase sí la señala como expectativa
   fuerte para tokens "con decisiones de arquitectura nuevas" — que es
   exactamente este caso (blockchain propia desde cero).

Esto **no** significa que Kraken vaya a aprobar la solicitud hoy — ver
sección 4 — solo que es la opción donde tiene más sentido invertir el
trabajo de preparación en esta etapa.

## 4. Bloqueos concretos para poder activar trading (en cualquiera de los dos)

**Actualizado 2026-12-18 — dos de los seis puntos originales ya se
resolvieron** (código fuente público, explorador público); se conservan
acá, tachados, en vez de borrarlos:

1. ~~Código fuente público. Hoy vive solo en esta máquina...~~ **Resuelto
   el 2026-12-17/18**: publicado en `github.com/AINSIDME/sixcoin`.
2. **Una red real más allá de localhost — parcialmente resuelto.**
   Mainnet lanzado el 2026-12-15, con nodo semilla alcanzable por
   internet. Lo que falta todavía: más de un operador independiente
   verificado (solo el dueño del proyecto corre un nodo hoy, hasta donde
   se sabe), y cualquier usuario ajeno al proyecto. *Acción: decisión
   tuya — invitar o esperar a otros operadores es un paso distinto de
   haber lanzado la red.*
3. **Auditoría externa.** Sigue pendiente. Existe ahora una auto-auditoría
   interna con 20 hallazgos reales corregidos (ver fila "Auditorías" en
   la sección 1) — útil como preparación, no un sustituto de una auditoría
   independiente. *Acción: contratar una firma de auditoría — tiene costo
   real.*
4. ~~Explorador de bloques público. No existe...~~ **Resuelto el
   2026-12-17/18**: `https://sixc.org/explorer.html`, desplegado y
   funcionando.
5. **Entidad legal / cumplimiento.** Sigue sin existir. Ver
   `docs/LEGAL_BRIEFING_ISRAEL.md` (actualizado 2026-12-18) para el estado
   exacto de lo que se necesita decidir, ahora que el mainnet ya está
   lanzado — ese documento marca explícitamente que esto ya no es
   hipotético.
6. **Market maker / liquidez.** Sin cambios: ninguno de los dos exchanges
   provee liquidez, y sin mercado real no hay a quién designar. Ver
   `docs/LIQUIDITY_PLAN.md`.

De los seis puntos originales, los dos que SÍ dependían solo de este
repositorio (publicar el código, construir y publicar un explorador) ya
están resueltos. Los cuatro restantes siguen siendo decisiones y recursos
que dependen de vos, no de más código.

## 5. Lo que explícitamente NO se hizo (y no se va a hacer sin tu aprobación)

- No se envió ninguna solicitud a Kraken ni a Coinbase.
- No se firmó ningún acuerdo.
- No se vendió, prometió ni distribuyó ningún coin a un tercero. (El
  mainnet en sí **sí se lanzó**, el 2026-12-15 — ver sección 1, fila
  "Red" — pero lanzar la red no es lo mismo que vender o prometer el
  activo a nadie, y esto último sigue sin ocurrir.)
- No se usó, movió ni prometió ningún fondo real.

El borrador de la sección 3 de `docs/LISTING_APPLICATION_DRAFT_KRAKEN.md`
es exactamente eso — un borrador para que lo revises — y el acceso al
formulario real de Kraken requiere login, así que ni siquiera hay forma de
enviarlo automáticamente aunque quisiera.
