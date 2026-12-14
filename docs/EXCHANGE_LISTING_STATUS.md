# Estado real del proyecto frente a un listado en un exchange

Fecha de esta revisión: **2026-12-13**, actualizada el **2026-12-14** tras la
corrida real entre dos dispositivos físicos (ver fila "Red" y sección 4,
punto 2). Estado de cada afirmación marcado
como **[DEMOSTRADO]**, **[ESTIMADO]** o **[PENDIENTE]**, igual que en el
resto de `docs/`.

## 0. Veredicto, antes de los detalles

**Hoy, ni Kraken ni Coinbase aceptarían una solicitud de listado para este
proyecto**, independientemente de cómo se redacte el formulario. No es una
cuestión de completar mejor el papeleo: faltan condiciones de base que
ninguno de los dos exchange negocia (código fuente público, una red real
más allá de un localhost, y — para Coinbase en particular — auditoría
externa). La sección 4 detalla exactamente qué falta.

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
| **Código fuente** | Existe, en este equipo, en un repositorio Git local. **No está publicado en GitHub ni en ningún host público** — no hay URL que un exchange o un auditor externo pueda abrir. | **[PENDIENTE]** — bloqueador duro, ver sección 4 |
| **Red** | Dos redes locales distintas (`local-dev` hasta 3 procesos; `testnet-v1` con transferencia y reinicio real de nodo) corrieron primero en `127.0.0.1`. **El 2026-12-14 se ejecutó además, por primera vez, una corrida real entre dos dispositivos físicos distintos** (esta PC Windows y un celular Android con Termux) sobre la misma red Wi-Fi doméstica: 13 bloques, convergencia en el mismo `tip_hash` verificada independientemente desde ambos lados, una transferencia confirmada, y recuperación tras reinicio real de proceso (`scripts/cross_machine_test.py`, detalle completo en `docs/CROSS_MACHINE_TEST_PLAN.md` sección 6). Sigue sin existir ninguna red alcanzable desde fuera de una LAN (sin NAT/port-forward real de por medio, sin operadores que no estén coordinados manualmente, sin más de 2 nodos simultáneos) ni ninguna mainnet. | **[DEMOSTRADO]** ambas redes locales y la corrida real entre dos dispositivos físicos en LAN; **[PENDIENTE]** una red alcanzable por internet (no solo LAN), más de 2 operadores simultáneos, y cualquier mainnet |
| **Explorador de bloques** | Construido (`scripts/explorer.py`): estructuralmente de solo lectura (sin ningún manejador de escritura, verificado por inspección en `tests/test_explorer.py`), corrido contra un nodo real local y sirviendo páginas de bloque/dirección por HTTP. **No está publicado ni es alcanzable fuera de esta máquina.** | **[DEMOSTRADO]** el mecanismo; **[PENDIENTE]** publicarlo |
| **Billetera** | CLI funcional con firma en dos fases (revisión humana antes de firmar — ver `sixcoin/wallet.py`), probada en `tests/test_wallet_security.py`. Ahora puede cifrarse en reposo con passphrase (AES-256-GCM + scrypt, vía la librería mantenida `cryptography`), con migración/respaldo/recuperación probados (`tests/test_wallet_encryption.py`) — el cifrado es opcional, no el default. Sin versión gráfica ni móvil, sin HSM. | **[DEMOSTRADO]** firma y cifrado opcional; **[PENDIENTE]** HSM/hardware wallet, UI |
| **Auditorías** | Ninguna auditoría de seguridad externa se realizó. Las pruebas automatizadas (484 tests, ver más abajo) son del propio autor del código, no de un tercero independiente. | **[PENDIENTE]** — requisito explícito de Coinbase, fuertemente recomendado por Kraken |

Pruebas automatizadas actuales: **484/484 pasan** (`pytest tests/`, corrida el
2026-12-13, reproducida además en un virtualenv limpio con instalación
hash-locked) — 81 pruebas distintas más 403 variantes parametrizadas de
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
bloque/cantidad de transacciones excesiva (`tests/test_consensus.py`). Ver
`docs/TEST_RESULTS.md` para el detalle histórico,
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

En orden de qué tan fuera del alcance de este repositorio está cada uno:

1. **Código fuente público.** Hoy vive solo en esta máquina. Sin una URL
   pública (ej. GitHub), ningún exchange puede siquiera empezar su
   revisión técnica. *Acción: decisión tuya — dónde publicarlo y bajo qué
   licencia.*
2. **Una red real más allá de localhost.** Ambos exchanges esperan una
   cadena viva con nodos, un explorador y, eventualmente, usuarios reales.
   El 2026-12-14 se demostró que el protocolo funciona entre dos
   dispositivos físicos distintos en una misma red local (ver fila "Red"
   arriba) — un paso real, pero todavía no es una red pública: falta
   alcanzabilidad por internet (NAT/port-forward real o un VPS con IP
   pública), más de dos operadores, y cualquier usuario ajeno al proyecto.
   Lanzar eso es, explícitamente, la fase que este proyecto decidió **no**
   hacer todavía (fondos reales, red pública). *Acción: decisión tuya, con
   todo lo que implica (operación 24/7, soporte, riesgo legal/regulatorio).*
3. **Auditoría externa.** Nadie ajeno a este chat revisó el código.
   *Acción: contratar una firma de auditoría — tiene costo real.*
4. **Explorador de bloques público.** No existe. Es construible, pero no
   trivial, y depende de que primero exista una red pública a la que
   apunte.
5. **Entidad legal / cumplimiento.** Listar un activo exige típicamente una
   entidad identificable detrás (para KYC/AML del proyecto, acuerdos con
   el exchange, y — en el caso de Kraken para la UE — un whitepaper MiCA
   presentado a un regulador). Nada de esto existe todavía para este
   proyecto.
6. **Market maker / liquidez.** Ninguno de los dos exchanges provee
   liquidez: la espera del proyecto. Sin mercado real, no hay a quién
   designar como market maker. Ver `docs/LIQUIDITY_PLAN.md` para las
   opciones (market maker contratado, uno propio, o ninguno al inicio) y
   qué tendría que existir antes de cualquiera de las tres -- un plan para
   evaluar, no un compromiso de liquidez.

Ninguno de estos seis puntos se resuelve escribiendo más código. Son,
todos, decisiones y recursos que dependen de vos, no de este repositorio.

## 5. Lo que explícitamente NO se hizo (y no se va a hacer sin tu aprobación)

- No se envió ninguna solicitud a Kraken ni a Coinbase.
- No se firmó ningún acuerdo.
- No se lanzó ninguna red pública ni mainnet.
- No se usó, movió ni prometió ningún fondo real.

El borrador de la sección 3 de `docs/LISTING_APPLICATION_DRAFT_KRAKEN.md`
es exactamente eso — un borrador para que lo revises — y el acceso al
formulario real de Kraken requiere login, así que ni siquiera hay forma de
enviarlo automáticamente aunque quisiera.
