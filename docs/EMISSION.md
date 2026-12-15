# Suministro máximo y emisión gradual

Estado de cada afirmación marcado como: **[DEMOSTRADO]** (probado en la red
local de este repositorio), **[ESTIMADO]** (cálculo aritmético con supuestos
explícitos, no corrido como código de consenso) o **[PENDIENTE]**.

## 1. Tres parametrizaciones distintas, y por qué

Desde esta revisión, `sixcoin/params.py` define **perfiles de red**
nombrados (`params.NETWORK_PROFILES`, aplicados con
`params.apply_network_profile(nombre)`) en vez de un único juego de
constantes global. Ninguno de los tres es, todavía, una decisión de
mainnet:

| Parámetro | `local-dev` (demo local, default histórico) | `testnet-v1` (testnet pública, nueva) | "producción" propuesta (sin implementar) |
|---|---:|---:|---:|
| `INITIAL_SUBSIDY` | 50 coins | 50 coins | 50 coins |
| `HALVING_INTERVAL` | 150 bloques | 1,000 bloques | 210,000 bloques |
| `TARGET_BLOCK_TIME_SECONDS` | 2 s | 20 s | 600 s (10 min, como Bitcoin) |
| `INITIAL_DIFFICULTY_BITS` | 16 | 21 | — (depende del hashrate real de la red, que no existe aún) |
| `ADDRESS_VERSION_BYTE` | `0x3F` | `0x7A` | — (a decidir) |
| **Suministro máximo** | ≈ 14,999.9999835 ≈ **15,000 coins** | ≈ 99,999.99989 ≈ **100,000 coins** | 20,999,999.9769 ≈ **21,000,000 coins** |
| Tiempo hasta supply máximo | ≈ 2.75 horas | ≈ 7.6 días | ≈ 132 años |

Los tres comparten la misma fórmula (`subsidy_at_height`, halving
geométrico) y el mismo código de consenso — difieren solo en los números,
nunca en la lógica. **[DEMOSTRADO]** por inspección: ninguna rama de
`chainstate.py` lee qué perfil está activo, solo lee las constantes del
módulo `params` en el momento de validar cada bloque.

`local-dev` y `testnet-v1` tienen, además, un **`NETWORK_MAGIC`** y un
**`ADDRESS_VERSION_BYTE`** distintos entre sí — una transacción firmada bajo
un perfil no verifica bajo el otro (se rechaza como "wrong-network"), y una
dirección generada bajo un perfil no decodifica bajo el otro (se rechaza
como "invalid address version byte"). **[DEMOSTRADO]**
(`tests/test_network_profiles.py`).

Las tablas de este documento usan, cada una, la parametrización que
corresponde a lo que miden: la sección 2 usa la propuesta de "producción"
(porque "cuántas monedas en el año 1/5/10/20" solo tiene sentido con un
tiempo de bloque realista); la sección 5 usa `local-dev`, porque ahí es
donde corren hoy las pruebas automatizadas; la sección 7 (nueva) compara
las tres y recomienda un camino.

## 2. Suministro máximo propuesto (parametrización de producción)

**Cifra:** 20,999,999.9769 ≈ **21,000,000 coins**, igual orden que Bitcoin.

**Justificación de la cifra** — no es una copia del número de Bitcoin, es la
misma fórmula de halving geométrico aplicada independientemente:

```
suministro_máximo = INITIAL_SUBSIDY × HALVING_INTERVAL × Σ(h=0..32) 1/2^h
                   ≈ INITIAL_SUBSIDY × HALVING_INTERVAL × 2
                   = 50 × 210,000 × 2
                   = 21,000,000
```

La recompensa llega exactamente a 0 en el halving 33 (altura 6,930,000,
`INITIAL_SUBSIDY >> 33 == 0` en aritmética entera de 64 bits), momento en el
que el suministro deja de crecer para siempre: **[DEMOSTRADO]** como
propiedad de la función pura `subsidy_at_height()`, ver sección 5.1. Que el
total converja a ~21M en vez de crecer sin límite es consecuencia matemática
directa de la serie geométrica, no una meta elegida por separado.

### Emisión por año (bloques de 10 min, calendario real) — **[ESTIMADO]**

Supuesto: el tiempo de bloque objetivo se mantiene en 600s en promedio
(el retargeting lo persigue, no lo garantiza período a período).

| Año | Altura aprox. | Suministro acumulado | % del máximo |
|---:|---:|---:|---:|
| 0  | 0         | 0                | 0.00%  |
| 1  | 52,596    | 2,629,800 coins  | 12.52% |
| 5  | 262,980   | 11,824,500 coins | 56.31% |
| 10 | 525,960   | 17,074,500 coins | 81.31% |
| 20 | 1,051,920 | 20,346,750 coins | 96.89% |

## 3. Emisión inicial, quema y comisiones

- La emisión del bloque génesis (altura 0) **está incluida** en el máximo
  total: `subsidy_at_height(0) == INITIAL_SUBSIDY`, igual que cualquier otro
  bloque, sin caso especial que la excluya de la serie. **[DEMOSTRADO]**
  (`tests/test_emission.py::test_genesis_counts_toward_supply`).
- Quemar monedas (enviarlas a una salida que nadie puede gastar) reduce el
  *UTXO set* gastable pero **no modifica** `subsidy_at_height()`, que
  depende únicamente de la altura de bloque. No existe ningún camino de
  código que incremente la emisión futura en función de monedas quemadas.
  **[DEMOSTRADO]** por inspección: `subsidy_at_height()` no recibe el UTXO
  set como argumento, es imposible que lo consulte.
- Las comisiones (`fee = Σ(inputs) − Σ(outputs)` en `transaction.py`) salen
  de monedas ya existentes que un emisor decide no recuperar como vuelto;
  nunca se crean monedas para pagarlas. El bloque solo puede acuñar hasta
  `subsidy_at_height(height) + Σ(fees)`, nunca más. **[DEMOSTRADO]**
  (`chainstate.py::_validate_and_apply_txs`, probado en
  `tests/test_consensus.py::test_reject_excessive_coinbase`).

## 4. Sin llave de administrador

`subsidy_at_height()` es una función pura de `height` sobre constantes
definidas en `params.py`; no existe ningún campo en un bloque, transacción o
mensaje P2P que permita a un nodo, minero o validador fijar un subsidio
distinto del que esa función determina — `chainstate.py` la vuelve a
calcular de forma independiente en cada nodo, nunca confía en la cifra que
el bloque entrante declara (ver `_validate_and_apply_txs`). **[DEMOSTRADO]**
por inspección de código: no hay una ruta de ejecución que acepte un
parámetro de "subsidio" desde fuera de `params.py`.

Regla para actualizaciones futuras (ver `docs/ROADMAP_PENDING.md`, sección
de actualizaciones de consenso): un cambio de reglas solo puede **mantener
igual o reducir** la emisión máxima o la emisión por bloque, nunca
aumentarla. Esto no está todavía mecanizado como una comprobación en código
(no hay aún sistema de activación de soft-forks implementado), así que hoy
es una regla de diseño documentada, no una propiedad verificada en tiempo de
ejecución. **[PENDIENTE]**.

## 5. Pruebas ejecutadas (parametrización real de este prototipo)

Ver `tests/test_emission.py` y `tests/TEST_RESULTS.md` para la salida real.
Resumen de qué se prueba:

1. **Último bloque con emisión / primero sin emisión**: prueba de función
   pura sobre `subsidy_at_height()` en los límites exactos de producción
   (altura 6,929,999 → recompensa > 0; altura 6,930,000 → recompensa == 0),
   sin necesidad de minar 6.9 millones de bloques. **[DEMOSTRADO]**
2. **Lo mismo pero minado de verdad end-to-end**: con un calendario de
   halving reducido a propósito para la prueba (monkeypatch de
   `HALVING_INTERVAL`), se minan bloques reales a través de
   `chainstate.accept_block()` hasta cruzar un halving hasta subsidio cero,
   confirmando que el *mismo código* que corre en producción rechaza
   correctamente ambos lados del límite. **[DEMOSTRADO]**
3. **Recompensa excesiva**: un bloque cuyo coinbase reclama un valor mayor a
   `subsidy_at_height(height) + fees` es rechazado con `bad-coinbase-value`.
   **[DEMOSTRADO]**
4. **Reorganización**: se fuerza una reorganización de cadena y se recalcula
   el suministro total (`Σ valores del UTXO set`) antes y después,
   confirmando que coincide con `Σ subsidy_at_height(h) para h en 0..tip` más
   comisiones netas, en ambas ramas. **[DEMOSTRADO]**
5. **Mismo cómputo en los tres nodos**: en la demo de red de 3 nodos
   (`scripts/demo_three_nodes.py`), cada nodo corre su propia instancia de
   `Blockchain` y calcula el supply de forma totalmente independiente; se
   compara `Σ UTXO` entre los tres procesos tras la convergencia.
   **[DEMOSTRADO]**

## 6. Cómo se financiaría la seguridad cuando la emisión baje o termine — **[ESTIMADO]**

Igual que en Bitcoin, pasado el punto de emisión cero toda la recompensa de
minería proviene de comisiones. Esto es una pregunta económica abierta, no
algo que este prototipo de laboratorio pueda demostrar — solo se puede
estimar con supuestos explícitos:

| Supuesto de uso | Tx/bloque | Fee promedio (coins) | Bloques/día (10 min) | Ingreso diario en fees |
|---|---:|---:|---:|---:|
| Uso bajo | 500 | 0.0001 | 144 | 7.2 coins/día |
| Uso medio | 2,000 | 0.001 | 144 | 288 coins/día |
| Uso alto (saturado) | `MAX_BLOCK_TXS`−1 = 1,999 | 0.01 | 144 | 2,878.6 coins/día |

Estos números **no dicen nada** sobre si ese ingreso en comisiones alcanza
para sostener el hashrate/participación de validadores necesario para que
el costo de reescribir el historial siga siendo prohibitivo (ver
`docs/SECURITY_COMPARISON.md`, fila "costo de alterar el historial") — esa
comparación depende del precio de mercado de la moneda, que ningún cálculo
de laboratorio puede fijar. Es, explícitamente, la misma incertidumbre que
enfrenta Bitcoin a medida que su propia emisión decae; no se reclama haberla
resuelto.

## 7. Recomendación para mainnet, y por qué `testnet-v1` no es esa decisión

### Suministro proyectado a 1, 5, 10 y 20 años, por parametrización

Calculado exacto (`subsidy_at_height()` sumada bloque a bloque, no
interpolado), asumiendo bloques exactamente al tiempo objetivo cada uno
(sin variación real de hashrate):

| Parametrización | Máximo | Año 1 | Año 5 | Año 10 | Año 20 |
|---|---:|---:|---:|---:|---:|
| `local-dev` (halving 150 bloques, 2s/bloque) | 15,000.0000 | 15,000.0000 (100%) | 15,000.0000 (100%) | 15,000.0000 (100%) | 15,000.0000 (100%) |
| `testnet-v1` (halving 1,000 bloques, 20s/bloque) | 99,999.9999 | 99,999.9999 (100%) | 99,999.9999 (100%) | 99,999.9999 (100%) | 99,999.9999 (100%) |
| **Propuesta de producción** (halving 210,000 bloques, 600s/bloque) | **20,999,999.9769** | 2,628,050.0000 (12.5%) | 11,820,025.0000 (56.3%) | 17,070,012.5000 (81.3%) | 20,345,626.5625 (96.9%) |

`local-dev` y `testnet-v1` ya agotaron su máximo mucho antes de cumplir un
año (horas y días respectivamente, sección 1) — por eso su columna no
cambia: están pensadas para observar el ciclo completo rápido, no para
modelar una curva de décadas. La columna que importa para decidir mainnet
es la de "Propuesta de producción": su forma (arranca empinada, se achata)
es la misma curva geométrica de Bitcoin, con los mismos parámetros de
Bitcoin (210,000 bloques, 10 min) — **[ESTIMADO]**, calculado con
aritmética exacta a partir de parámetros nunca ejecutados como código de
consenso a esa escala, no observado en una red real.

**Recomendación: adoptar la "propuesta de producción" (`HALVING_INTERVAL =
210,000`, bloques de 10 min, máximo ≈21,000,000 coins) como punto de
partida para mainnet** — no porque copiar el orden de magnitud de Bitcoin
sea en sí mismo una ventaja técnica, sino por tres razones concretas:

1. **Es un parámetro ya entendido y auditable por terceros.** Cualquiera
   que evalúe este proyecto (un exchange, un auditor, otro desarrollador)
   ya tiene intuición sobre qué implica un halving cada ~4 años con bloques
   de 10 minutos — reduce cuánto hay que explicar y revisar desde cero.
2. **Suministro finito sin ambigüedad inflacionaria.** La serie geométrica
   converge a una cifra fija y conocida de antemano (sección 2), sin
   necesidad de un mecanismo de gobernanza que decida la emisión después
   del lanzamiento.
3. **No depende de que este laboratorio mida algo que no puede medir.** La
   alternativa — elegir un `TARGET_BLOCK_TIME_SECONDS` "optimizado" para
   esta cadena en particular — requeriría datos reales de propagación de
   bloques en una red con nodos geográficamente distribuidos, que no existe
   todavía (ver `docs/ROADMAP_PENDING.md`). Partir del valor de Bitcoin es
   la opción que menos supuestos no verificados introduce.

**Actualización 2026-12-13: confirmada.** Confirmaste esta propuesta
(`HALVING_INTERVAL=210,000`, bloques de 10 min, subsidio inicial 50 coins,
máximo ≈20,999,999.9769 coins) y el ticker `SIXC`. El perfil `"mainnet"`
ya existe en `sixcoin/params.py::NETWORK_PROFILES` con estos parámetros
exactos — **[DEMOSTRADO]** `tests/test_network_profiles.py::test_mainnet_profile_is_distinct_from_both_test_profiles`
y `tests/test_emission_immutability.py` (que ahora también pinea
`"mainnet"`, igual que a `local-dev`/`testnet-v1`, contra un cambio
accidental futuro).

Dos cosas siguen explícitamente sin decidir, a propósito, y no están
implicadas por lo anterior:
- **`INITIAL_DIFFICULTY_BITS`** en el perfil `"mainnet"` es un *placeholder*
  (mismo orden de magnitud que `testnet-v1`), no una medición — depende del
  hashrate real de la red, que no puede existir antes de que la red exista.
  Requiere recalibrarse con `scripts/calibrate_mining.py` contra hardware
  de minado real antes de un lanzamiento honesto.
- **El timestamp de génesis** (`genesis_timestamp` en el perfil) es la
  fecha en que confirmaste estos parámetros, no necesariamente la fecha de
  lanzamiento — se puede (y probablemente deba) fijar con un timestamp real
  al momento del lanzamiento efectivo.
- **Definir el perfil en código es reversible** (es configuración, nada
  minó todavía contra él). **Correr `genesis-init --network-profile
  mainnet` y distribuir el `genesis.json` resultante es el acto real e
  irreversible de lanzamiento, y eso NO se hizo** — sigue sujeto a tu
  aprobación explícita por separado, igual que la publicación del código y
  cualquier despliegue público (ninguno de los cuales existe todavía, así
  que lanzar mainnet hoy no tendría a quién más sumarse).

Una vez que exista un genesis real y distribuido, cambiar `HALVING_INTERVAL`
o el máximo sería un cambio de consenso incompatible con la cadena ya
existente (un hard fork) — y hoy no existe un mecanismo de activación de
cambios de consenso (ver `docs/ROADMAP_PENDING.md`, sección de
gobernanza), así que esa decisión, una vez tomada el genesis lanzado, sería
efectivamente irreversible con las herramientas actuales.

### Por qué `testnet-v1` usa un tercer juego de números, a propósito

`testnet-v1` (sección 1) **no es un borrador de la decisión de mainnet** —
es deliberadamente más rápido (máximo ≈100,000 coins en ≈7.6 días) para que
una red pública real, con operadores independientes, pueda observar en
días un ciclo de emisión completo — incluyendo la caída de la recompensa de
bloque a cero — en vez de en 132 años. Mezclar esto con la decisión de
mainnet sería un error: por eso tiene su propio `NETWORK_MAGIC` y
`ADDRESS_VERSION_BYTE`, que hacen que una transacción o dirección de
`testnet-v1` sea rechazada explícitamente si se intenta usar bajo cualquier
otro perfil. **[DEMOSTRADO]** (`tests/test_network_profiles.py`).

### Cómo cambia el presupuesto de seguridad cuando bajan las recompensas

La tabla de la sección 6 (estimación en coins/día de comisiones, bajo los
parámetros de `local-dev`) muestra el mecanismo pero no su escala temporal
real. Con `testnet-v1`, por primera vez en este proyecto, **la transición
completa de "ingreso dominado por la recompensa de bloque" a "ingreso
dominado por comisiones" ocurre en días, no en décadas**, lo que la hace
observable empíricamente por primera vez — algo que ni este prototipo ni
Bitcoin mismo pueden mostrar hoy sobre su propia red real a escala de
producción. **Esa medición todavía no se ejecutó** (requeriría dejar
corriendo `testnet-v1` con tráfico de transacciones real durante varios
días) — queda **[PENDIENTE]**, ahora con una ruta concreta para dejar de
estarlo, en vez de ser una pregunta que solo se puede estimar en papel.

## 8. Por qué no hay (ni habrá, sin revisar esto primero) un founder allocation

El 2026-12-14 se evaluó brevemente declarar un founder allocation del 10%
del suministro máximo de mainnet, y se revirtió el mismo día antes de
comitearse, por una razón concreta: `docs/LEGAL_BRIEFING_ISRAEL.md`
(preparado para la primera consulta legal, todavía no realizada) afirma
explícitamente que **"no hay pre-mine, founder allocation, ni balance
reservado de ningún tipo en el código"** -- ese es justamente el argumento
que sostiene que SixCoin no se parece a una oferta de valores regulada
(nadie tiene una ventaja especial sobre los demás, igual que Bitcoin).
Introducir una reserva declarada antes de esa consulta legal habría hecho
falsa esa afirmación sin que ningún abogado hubiera evaluado la implicancia.

**La alternativa que sí cumple el mismo objetivo sin ese riesgo:** minar en
igualdad de condiciones cuando exista un génesis real de mainnet. Como el
lanzamiento no se anuncia públicamente el mismo instante en que se crea el
génesis, quien mina primero -- sin que el código le dé ninguna ventaja
especial, solo por estar ahí antes que nadie más -- acumula bloques
exactamente como lo hizo Satoshi con los primeros bloques de Bitcoin. Es
la misma lógica que ya se usó en `testnet-v1` (sección 1) y en el nodo
solitario corriendo hoy: ninguna regla de consenso distingue esa minería de
la de cualquier otro participante futuro, así que no contradice nada de lo
ya escrito en el brief legal.

Si en algún momento se quiere reconsiderar un founder allocation declarado
formalmente, eso debe entrar a la consulta legal **antes** de decidirse, no
después -- queda explícitamente **[PENDIENTE]**, no descartado para
siempre, solo condicionado a esa revisión.
