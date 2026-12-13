# Suministro máximo y emisión gradual

Estado de cada afirmación marcado como: **[DEMOSTRADO]** (probado en la red
local de este repositorio), **[ESTIMADO]** (cálculo aritmético con supuestos
explícitos, no corrido como código de consenso) o **[PENDIENTE]**.

## 1. Dos parametrizaciones distintas, y por qué

Este repositorio corre con los parámetros de `sixcoin/params.py`, elegidos
deliberadamente **rápidos** para que una demo local pueda minar suficientes
bloques como para observar el calendario de emisión completo en minutos:

| Parámetro | Valor en este prototipo | Valor "producción" propuesto |
|---|---:|---:|
| `INITIAL_SUBSIDY` | 50 coins | 50 coins |
| `HALVING_INTERVAL` | 150 bloques | 210,000 bloques |
| `TARGET_BLOCK_TIME_SECONDS` | 5 s | 600 s (10 min, como Bitcoin) |
| Tiempo hasta supply máximo | ≈ 13.3 horas | ≈ 132 años |

Las dos tablas de este documento corresponden a **parametrizaciones
distintas**: la sección 2 usa los valores de producción propuestos (porque
"cuántas monedas en el año 1/5/10/20" solo tiene sentido con un tiempo de
bloque realista); la sección 5 usa los valores reales del prototipo, porque
ahí es donde se *ejecutan* las pruebas.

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
