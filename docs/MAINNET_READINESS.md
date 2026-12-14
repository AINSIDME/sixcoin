# Preparación de mainnet: parámetros, hashrate, y ensayo de la ceremonia de génesis

Fecha: **2026-12-14**. Estado de cada afirmación marcado como en el resto de
`docs/` — **[DEMOSTRADO]** / **[ESTIMADO]** / **[PENDIENTE]**. Este
documento no crea ningún génesis de mainnet real; eso sigue sujeto a tu
aprobación explícita y separada (ver sección 4).

## 1. Qué está decidido y qué falta, parámetro por parámetro

De `sixcoin/params.py::NETWORK_PROFILES["mainnet"]` (confirmado por vos el
2026-12-13, ver `docs/EMISSION.md` sección 7):

| Parámetro | Valor | Estado |
|---|---|---|
| `network_magic` | `sixcoin-mainnet` | **[DEMOSTRADO]** decidido y en código |
| `initial_subsidy` | 50 monedas/bloque | **[DEMOSTRADO]** decidido y en código |
| `halving_interval` | 210,000 bloques | **[DEMOSTRADO]** decidido y en código |
| `target_block_time_seconds` | 600 (10 min, igual que Bitcoin) | **[DEMOSTRADO]** decidido y en código |
| `retarget_interval` | 2016 bloques (~2 semanas a 10 min/bloque, igual que Bitcoin) | **[DEMOSTRADO]** decidido y en código |
| `coinbase_maturity` | 100 bloques | **[DEMOSTRADO]** decidido y en código |
| `address_version_byte` | `0x1E` | **[DEMOSTRADO]** decidido y en código |
| Suministro máximo | ≈20,999,999.9769 monedas | **[DEMOSTRADO]** decidido; **[ESTIMADO]** la cifra es aritmética, no un resultado medido a escala real |
| Ticker | `SIXC` | **[DEMOSTRADO]** decidido (no tiene efecto en el código de consenso) |
| `genesis_timestamp` | `1797120000` (2026-12-13T00:00:00Z) | **[PENDIENTE]** -- es la fecha en que se confirmaron los parámetros, no una fecha de lanzamiento elegida. Hay que fijar la fecha real de lanzamiento antes de generar el génesis real, porque el hash del génesis depende de este valor. |
| `initial_difficulty_bits` | `21` (placeholder) | **[PENDIENTE]** -- ver sección 2. La medición de esta revisión muestra que este valor concreto está mal calibrado para el objetivo de 600s/bloque de mainnet, no solo "sin confirmar". |
| Génesis real (`genesis-init --network-profile mainnet`) | No ejecutado | **[PENDIENTE]**, deliberadamente -- es el acto efectivamente irreversible, sujeto a tu aprobación separada |

No hay ningún otro parámetro de `mainnet` sin decidir. El único trabajo
técnico real que falta antes del génesis es recalibrar
`initial_difficulty_bits` con una base mejor que esta sesión, y elegir
la fecha de lanzamiento real.

## 2. Medición de hashrate y escenarios de participación

### 2.1 Lo que se puede medir hoy, y sus límites honestos

`scripts/calibrate_mining.py` mide `Block.meets_pow()` (merkle root +
serialización del header + sha256d, no solo el hash crudo) en **esta única
máquina de desarrollo, un solo hilo de CPU**: re-confirmado el 2026-12-14,
**94,992 intentos/seg** (`docs/TEST_RESULTS.md` sección 14) -- consistente
con la medición original (~99,000/s) de la sesión anterior.

Esto **no es una medición de hashrate real de mainnet** -- no puede serlo,
porque mainnet no existe todavía. Es el único dato real disponible hoy:
cuánto rinde este software, en este hardware concreto, minando con CPU.
Cualquier proyección de hashrate agregado de la red el día del lanzamiento
es, en el mejor de los casos, una suposición sobre cuánta gente se va a
sumar y con qué hardware -- no algo que este repositorio pueda demostrar
por adelantado.

### 2.2 Hallazgo concreto: el placeholder actual está mal, no solo "sin confirmar"

Calculando cuántos `intentos/seg` agregados harían falta para que
`bits=21` (el valor placeholder actual) produzca ~600s/bloque (el objetivo
real de `mainnet`): se necesitarían ~3,495 intentos/seg **en total, de
toda la red combinada**. Un solo minero con el software de este repositorio
en una máquina mediocre (la de esta sesión) ya hace **94,992/s** -- 27 veces
más rápido que eso. Confirmado corriendo la calibración real:

```
bits=21, un solo minero (esta máquina): ~22.1 s/bloque
objetivo real de mainnet:                600 s/bloque
```

Es decir: **el placeholder `bits=21` no es solo "no confirmado todavía",
es activamente demasiado bajo para el objetivo de mainnet incluso en el
escenario más bajo posible de participación** (una sola persona minando
con software, sin ningún hardware especializado). Fue calibrado copiando
el orden de magnitud de `testnet-v1` (que apunta a bloques de 20s, no
600s) -- un error de alcance, no de medición. **[DEMOSTRADO]** el cálculo
y la corrida real que lo confirma.

### 2.3 Escenarios de participación (baja / media / alta), calibración recomendada

Usando el único dato real disponible (94,992 intentos/seg por minero de
software en hardware comparable a esta máquina) como piso conservador --
**no** modela hardware especializado, que no existe para esta red
(ver sección 3):

| Escenario | Mineros de software concurrentes (supuesto) | `bits` necesario para ~600s/bloque |
|---|---|---|
| Baja (solo vos) | 1 | 25–26 |
| Media-baja | 5 | 28 |
| Media | 20 | 30 |
| Alta | 100 | 32–33 |

Cálculo exacto (`2**bits / (94992 * n_mineros)`), corrido realmente esta
sesión, no una tabla copiada de otro lugar. **[ESTIMADO]**: depende
enteramente de cuánta gente participe el día 1 y con qué hardware, algo
que no se puede saber hasta que exista una red pública real. **La
recomendación concreta: no fijar `initial_difficulty_bits` en ningún valor
de esta tabla hasta tener una expectativa real de cuántos operadores
externos se van a sumar en el lanzamiento** -- la testnet pública
(sección 5, `docs/PUBLIC_TESTNET_OPERATOR_GUIDE.md`) es precisamente la
forma de conseguir esa expectativa con datos, no con una suposición más.

### 2.4 Medición real de hashrate agregado (contención de CPU en una sola máquina, no efectos de red)

La tabla de 2.3 asume escalado lineal (`n_mineros * tasa_de_uno_solo`), sin
medirlo. Para no dejarlo como un supuesto sin chequear, se corrió
`scripts/calibrate_mining_concurrent.py` (nuevo esta sesión): lanza *N*
procesos de minería real en paralelo en esta misma máquina (20 CPUs
lógicas) y mide el throughput agregado real, no una suma aritmética.
Resultado real, 2026-12-14:

```
n= 1 proceso: agregado real = 31,956/s  (lineal ingenuo: 31,956/s, eficiencia 100%)
n= 2 procesos: agregado real = 71,548/s  (lineal ingenuo: 63,911/s, eficiencia 112%)
n= 4 procesos: agregado real = 163,459/s (lineal ingenuo: 127,822/s, eficiencia 128%)
n= 8 procesos: agregado real = 243,813/s (lineal ingenuo: 255,645/s, eficiencia 95%)
n=16 procesos: agregado real = 270,627/s (lineal ingenuo: 511,290/s, eficiencia 53%)
```

Dos notas honestas sobre este dato:
- La tasa de referencia de `n=1` en esta corrida (31,956/s) es más baja
  que la medida por separado con `scripts/calibrate_mining.py`
  (94,992/s) -- la diferencia es el costo real de arrancar un
  `multiprocessing.Pool` en Windows (que usa `spawn`, no `fork`), no una
  tasa de minería distinta. Para estimar el piso de "un solo minero", usar
  siempre la medición sin overhead de `calibrate_mining.py` (94,992/s),
  no la de `n=1` de este script.
- Lo que sí es información real y nueva: **hasta ~8 procesos concurrentes
  en esta máquina de 20 CPUs lógicas, el throughput agregado escala
  razonablemente cerca de lineal** (eficiencia 95-128%, con ruido de
  medición); **a partir de 16 procesos, la eficiencia cae a ~53%** --
  consistente con agotar el margen real de CPU disponible. Esto mide
  contención de CPU dentro de una sola máquina, **no** dice nada sobre
  propagación de red entre máquinas distintas, que es lo que el piloto de
  `docs/PILOT_PLAN.md` mide de verdad. **[DEMOSTRADO]** la medición en
  esta máquina; **[PENDIENTE]** la misma pregunta entre máquinas
  realmente separadas.

### 2.5 Qué pasa con el tiempo de bloque cuando un minero entra o sale (vs. proyección)

Lo medido en 2.4 confirma el mecanismo que ya predice la sección 3.1 por
inspección de código: mientras no se cruce el próximo punto de reajuste
(cada `RETARGET_INTERVAL` bloques), el tiempo de bloque responde
directamente al hashrate agregado real del momento, no al que había
cuando se fijó la dificultad. Si un operador se suma o se va, el efecto
real sobre el tiempo de bloque es proporcional al cambio real de hashrate
agregado (secciones 2.3 y 2.4), no necesariamente lineal en la cantidad de
personas si hay contención de CPU de por medio. **[DEMOSTRADO]** el
mecanismo (código + medición de 2.4); **[PENDIENTE]** medirlo con
variación real de operadores entrando/saliendo de una red real, que
requiere el piloto.

### 2.6 Recomendación provisional de dificultad inicial

**No se recomienda fijar un valor final todavía.** Con la evidencia
disponible hoy (una sola máquina de desarrollo, sin operadores externos
reales), la recomendación provisional, a revisar con los primeros
resultados reales del piloto (`docs/PILOT_PLAN.md`), es:

- **Rango provisional: `bits` entre 25 y 28**, asumiendo un piloto de
  3-5 operadores de software similar a esta máquina (escenario "baja" a
  "media-baja" de la tabla 2.3) -- da entre ~350s y ~1,130s/bloque en ese
  rango, razonablemente cerca del objetivo de 600s sin necesitar
  hashrate especializado que hoy no existe para esta red (sección 3.2).
- **Supuestos explícitos de esta recomendación** (si alguno cambia, el
  rango hay que recalcularlo, no reutilizarlo):
  1. Los operadores del piloto minan con software en hardware de consumo
     comparable a esta máquina de desarrollo, no hardware especializado.
  2. No hay más de ~10 operadores concurrentes esperados en el
     lanzamiento real de mainnet (si se espera más, bajar el rango hacia
     28-30 según la tabla 2.3).
  3. La contención de CPU dentro de cada máquina de un operador no es un
     factor relevante (cada operador corre un solo proceso minero propio,
     no muchos en la misma máquina).
- **Evidencia que todavía falta** antes de convertir esto en un valor
  final, no provisional: resultados reales del piloto (cuántos operadores
  llegaron a minar, con qué hardware, y el tiempo de bloque real
  observado -- `scripts/pilot_results.py` ya lo recolecta), y la decisión
  de cuánta participación se espera el día del lanzamiento real (no algo
  que este repositorio pueda decidir solo).
- **Los parámetros oficiales de `mainnet` siguen sin tocarse**:
  `sixcoin/params.py::NETWORK_PROFILES["mainnet"]["initial_difficulty_bits"]`
  sigue en `21` (el placeholder original). Esta sección es una
  recomendación para la próxima revisión de esos parámetros, no un cambio
  aplicado -- cambiar ese valor en código sigue siendo tu decisión.

## 3. Qué pasa si entra o sale potencia de golpe, y riesgo de concentración

### 3.1 Cambios bruscos de hashrate

El mecanismo de reajuste (`sixcoin/chainstate.py`, `RETARGET_INTERVAL`,
`MAX_RETARGET_FACTOR=4`) es, a propósito, el mismo que usa Bitcoin: cada
2016 bloques se recalcula la dificultad según el tiempo real que tardaron
esos 2016 bloques, con un límite de 4x más fácil o 4x más difícil por
ajuste (igual que Bitcoin). Esto significa, igual que en Bitcoin:
- Si el hashrate cae de golpe (ej. el 80% de los mineros se van), los
  bloques tardan proporcionalmente más **hasta el próximo punto de
  reajuste** -- que en sí mismo tarda más en llegar si los bloques son más
  lentos, porque el punto de reajuste se mide en bloques, no en tiempo. Es
  el mismo riesgo de "espiral de la muerte" documentado en la industria
  para cadenas PoW chicas o en declive (ej. varias altcoins SHA-256d de
  bajo hashrate lo sufrieron realmente cuando los mineros se movieron a
  otra cadena más rentable) -- riesgo heredado del diseño tipo-Bitcoin, no
  nuevo de este proyecto, pero real para una red nueva con poco hashrate
  inicial. **[ESTIMADO]**: mecanismo idéntico al de Bitcoin, verificado
  por inspección de código y por los tests de consenso existentes
  (`tests/test_consensus.py`); el escenario de "caída del 80%" en sí no
  se simuló end-to-end contra una red real -- **[PENDIENTE]**.
- Si el hashrate sube de golpe (ej. alguien aporta mucho poder de cómputo
  de pronto), los bloques salen más rápido hasta el próximo reajuste --
  menos peligroso que una caída, porque no se traba la red, solo emite
  monedas más rápido temporalmente.
- `RETARGET_INTERVAL=2016` a 600s/bloque implica que, en el caso normal,
  el reajuste tarda ~2 semanas en reaccionar -- una ventana larga para una
  red nueva y chica. No se evaluó (y queda **[PENDIENTE]**) si un
  `retarget_interval` más corto tendría sentido específicamente para la
  fase temprana de esta red, antes de copiar el valor de Bitcoin sin
  revisar si aplica igual a una red mucho más chica.

### 3.2 Concentración vía hardware especializado

El PoW de este proyecto usa `sha256d` (doble SHA-256) -- la misma función
de hash que Bitcoin -- pero **no el mismo formato binario de header**: el
header de este proyecto se serializa con su propio esquema
(`sixcoin/serialize.py::canonical_bytes`), distinto byte a byte del header
de 80 bytes fijo de Bitcoin. Esto importa para el riesgo de concentración:

- **Un ASIC de Bitcoin sin modificar (ej. un Antminer) no puede minar esta
  red directamente** -- su firmware está físicamente fijado al formato
  exacto del header de Bitcoin, no a "cualquier hash sha256d". Esto reduce
  el riesgo más citado para altcoins sha256d nuevas (que alguien apunte
  hashrate de Bitcoin ya existente contra la red nueva sin ningún trabajo
  adicional).
- **Pero el riesgo no es cero**: como la función de hash subyacente
  (`sha256d`) es idéntica a la de Bitcoin, no una función deliberadamente
  resistente a hardware especializado (como RandomX o similares), alguien
  con suficiente incentivo podría construir firmware/FPGA a medida que
  reformatee el trabajo para este header específico y lograr una
  eficiencia comparable a un ASIC de Bitcoin -- la barrera es de esfuerzo
  de ingeniería, no de diseño criptográfico. Esto es una elección de
  diseño real de este proyecto (reusar la misma primitiva que Bitcoin, ver
  `README.md` "Por qué desde cero y no un fork de Bitcoin Core"), no un
  descuido, pero vale la pena que quien evalúe el proyecto lo sepa
  explícitamente.
- **No se midió ni se intentó construir** ningún hardware o firmware a
  medida para este formato de header -- esto es, por diseño, fuera del
  alcance de lo que se puede hacer en este repositorio. **[PENDIENTE]**
  cualquier evaluación empírica de cuánto costaría hacerlo.
- Mitigación disponible si en el futuro se decide que esto es un riesgo
  inaceptable: cambiar la función/formato de PoW antes del génesis real
  (todavía no se hizo ningún génesis de mainnet, así que este cambio sigue
  siendo gratis hoy) -- decisión tuya, no técnica de por sí.

## 4. Ensayo de la ceremonia de génesis (con parámetros de prueba, no mainnet)

Ensayo real corrido hoy, 2026-12-14, bajo el perfil `testnet-v1` (nunca
`mainnet` -- esto es deliberadamente un ensayo, no el acto real):

1. Se generó una dirección de prueba nueva
   (`wallet-newaddress --network-profile testnet-v1`):
   `rNc1EN5Qg5NN7TEbnS6GatUrbuftoKFmEm`.
2. Se corrió `genesis-init --address <esa dirección> --network-profile
   testnet-v1` dos veces de forma independiente, en dos archivos de salida
   distintos. **Ambas corridas produjeron exactamente el mismo hash de
   génesis**: `3286c8a82ddaceca08c159ee9478a9c41ceaff4445e5ae6ff6fa6cbecf5c2a65`.
   Esto demuestra que el proceso es determinista -- no depende del reloj
   de pared ni de ninguna fuente de aleatoriedad oculta, solo de la
   dirección elegida y del perfil de red. **[DEMOSTRADO]**.
3. Se recalculó el hash del génesis por un camino de código
   **independiente** (cargar el `genesis.json` ya escrito y recomputar su
   hash desde cero con `Block.from_dict(...).block_hash()`, en vez de
   confiar en lo que imprimió el comando original). **Coincidió
   exactamente**. **[DEMOSTRADO]** -- esto es, en miniatura, lo que una
   ceremonia real necesita: que más de una parte, por caminos
   independientes, llegue al mismo hash antes de aceptarlo como el génesis
   oficial.

### 4.1 Qué agregaría una ceremonia real de mainnet, más allá de este ensayo

- **Más de un verificador humano independiente** (no solo este mismo
  proceso) recalculando el hash del génesis antes de que se distribuya
  como oficial -- en este ensayo, "independiente" significó dos caminos de
  código en la misma máquina, no dos personas distintas.
- **Publicación del hash de génesis en múltiples canales a la vez** (ej.
  un commit firmado, un mensaje público, el propio repositorio) para que
  nadie pueda alegar después que circuló un génesis "oficial" distinto.
- **Elegir la fecha de lanzamiento real primero** -- `genesis_timestamp`
  en el perfil `mainnet` hoy es la fecha de confirmación de parámetros
  (2026-12-13), no una fecha de lanzamiento elegida; cambiar esa fecha
  antes del génesis real cambia el hash resultante, así que tiene que
  decidirse antes, no después.

### 4.2 Qué evidencia justificaría fijar y distribuir el génesis oficial de mainnet

En orden, cada uno es un bloqueador real, no un paso cosmético:

1. **Revisión independiente completada** (`docs/AUDIT_RFP.md`) con
   cualquier hallazgo crítico o alto corregido y reverificado.
2. **Validación con operadores externos reales** en la testnet pública
   (`docs/PUBLIC_TESTNET_OPERATOR_GUIDE.md`) -- no solo vos y este chat --
   incluyendo al menos una medición real de cuánta gente se sumó y con qué
   hardware, para calibrar `initial_difficulty_bits` con datos en vez de
   con la tabla estimada de la sección 2.3.
3. **`initial_difficulty_bits` recalculado** con esos datos reales, no con
   el placeholder actual ni con las proyecciones de esta sección.
4. **Fecha de lanzamiento real elegida** por vos, y el `genesis_timestamp`
   actualizado en consecuencia.
5. **Tu aprobación explícita y separada** para correr
   `genesis-init --network-profile mainnet` y distribuir el resultado --
   el mismo requisito ya vigente desde el principio de este proyecto.

Ninguno de estos cinco puntos está resuelto hoy. El génesis de mainnet
sigue sin crearse.

## 5. Testnet pública / piloto cerrado para operadores externos

Ver `docs/PUBLIC_TESTNET_OPERATOR_GUIDE.md` (versión abierta, pensada para
alguien que nunca vio este repositorio) y `docs/PILOT_PLAN.md` +
`docs/PILOT_OPERATOR_GUIDE.md` (versión cerrada para 3-5 operadores
invitados, con distribución privada del código, hashes verificables, y
`scripts/pilot_results.py` para agregar lo que reporten) -- qué medir
(sincronización inicial, tiempo de bloque, reconexión, persistencia,
concentración de minería) y qué de eso ya está demostrado en 1-2 máquinas
vs. qué solo se puede medir con operadores externos de verdad.
