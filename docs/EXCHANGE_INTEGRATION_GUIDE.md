# Guía de integración técnica para un exchange

Esta guía describe cómo un integrador (ej. el equipo de "listings" de un
exchange) sincronizaría un nodo, detectaría depósitos, contaría
confirmaciones, manejaría una reorganización de cadena, y probaría
retiros — **usando únicamente mecanismos que ya existen y están probados
en este repositorio**, corriendo en la red de pruebas local. Estado de
cada afirmación marcado como en el resto de `docs/`.

## 1. Sincronizar un nodo

```bash
# 1. Compartir el mismo genesis.json que el resto de la red (todo nodo que
#    use un genesis distinto arranca una cadena distinta e incompatible).
python -m sixcoin.cli node \
  --host 0.0.0.0 --port 19401 \
  --rpc-host 127.0.0.1 --rpc-port 19501 \
  --genesis genesis.json \
  --peers <host_del_resto_de_la_red>:<puerto> \
  --chain-store chain.json \
  --name exchange-node
```

- `--chain-store` (agregado en esta revisión) persiste la cadena activa en
  disco como lista de bloques, y la vuelve a validar por completo —
  nunca la confía ciegamente — en cada arranque, por el mismo camino de
  consenso que validaría un bloque recibido por red. **[DEMOSTRADO]**
  (`tests/test_persistence.py`: un nodo nuevo, apuntando al mismo archivo,
  recupera exactamente el mismo `tip_height` y el mismo saldo que el nodo
  que lo escribió, incluso tras un reinicio real del proceso — verificado
  además manualmente deteniendo y volviendo a levantar el nodo que minó
  hasta el primer halving de este proyecto).
- Al conectar con `--peers`, el nodo pide bloques faltantes (`get_blocks`)
  y converge a la cadena de mayor trabajo acumulado, igual que cualquier
  otro nodo — no hay un modo especial de "nodo de exchange". **[DEMOSTRADO]**
  en `scripts/demo_three_nodes.py` (3 procesos reales, convergencia
  verificada independientemente en cada uno).
- Hoy esto solo puede probarse contra la red local de este proyecto. Contra
  una red pública real, el tiempo de sincronización de un nodo nuevo nunca
  se midió. **[PENDIENTE]**

## 2. Detectar depósitos

Nuevo módulo `sixcoin/exchange_integration.py::scan_deposits(chain, address)`:
lee directamente el mismo `UTXOSet` que el consenso mantiene (nunca una
copia ni una caché), y devuelve, para cada UTXO que paga a `address`, su
valor, altura, y confirmaciones actuales.

```python
from sixcoin.exchange_integration import scan_deposits
deposits = scan_deposits(node.chain, direccion_de_deposito_del_cliente)
```

Por RPC equivalente: `GET /utxos?hash160=<hash160_del_cliente>` ya existe
y devuelve la misma información (usado por `wallet-balance`/`wallet-send`).
**[DEMOSTRADO]** (`tests/test_exchange_integration.py::test_deposit_detected_with_growing_confirmations`):
se arma una transacción de depósito real, se confirma en un bloque, y se
verifica que `scan_deposits` la reporta con el valor exacto y 1
confirmación, creciendo a 4 tras minar 3 bloques más encima.

## 3. Calcular confirmaciones

```
confirmaciones = altura_del_tip - altura_donde_se_minó_el_depósito + 1
```

Misma convención que Bitcoin (`confirmations_for_height()` en el módulo
nuevo). **[DEMOSTRADO]** por el mismo test de la sección 2.

**Qué profundidad de confirmación usar antes de acreditar un depósito es
una decisión de riesgo del integrador, no una propiedad que el protocolo
pueda certificar** — ver sección 4, donde se muestra exactamente por qué
un número bajo de confirmaciones no es seguro.

## 4. Manejar una reorganización de cadena

`tests/test_exchange_integration.py::test_reorg_can_remove_a_shallow_deposit`
demuestra el caso real que un integrador debe temer: una transacción de
depósito se confirma con **1 confirmación** en una rama; una rama
competidora con más trabajo acumulado (dos bloques construidos en paralelo
sobre el mismo punto de bifurcación) gana la reorganización; el depósito,
al no estar en la rama ganadora, **desaparece por completo** de
`scan_deposits()` después de la reorganización. **[DEMOSTRADO]**

Esto no es un bug: es exactamente la garantía de PoW funcionando como se
espera (la cadena con más trabajo gana), y es la misma razón por la que
ningún exchange real acredita depósitos de Bitcoin a 1 confirmación. La
mitigación estándar — exigir una profundidad de confirmación mayor que
cualquier reorganización que el integrador esté dispuesto a tolerar — es
una política del integrador, no algo que este código decida por él.
**No existe ninguna profundidad que elimine el riesgo matemáticamente**,
solo que lo reduzca; cuantificar ese riesgo para una red real requiere
datos de hashrate/participación reales que una red local de prueba no
puede producir. **[PENDIENTE]** cualquier afirmación sobre "cuántas
confirmaciones alcanzan" fuera de este laboratorio.

El motor de consenso (`chainstate.py::accept_block`) ya maneja la
reorganización de forma segura del lado del nodo — nunca deja el UTXO set
en un estado parcialmente aplicado, ver la "Nota de diseño (reorg)" en
`docs/THREAT_MODEL.md` — el integrador solo necesita re-consultar
`scan_deposits()` después de cada bloque nuevo, no reimplementar ninguna
lógica de rollback.

## 5. Probar retiros

`tests/test_exchange_integration.py::test_withdrawal_round_trip` ejecuta
un retiro completo con el mismo mecanismo de firma en dos fases que usa
cualquier wallet de este proyecto (`prepare_send` → revisión humana del
destino/monto exactos → `approve_and_sign` → difusión):

1. `prepare_send(...)` arma la solicitud exacta (destino, monto, fee).
2. Un humano (o, en un exchange real, un proceso de aprobación interno)
   revisa exactamente esos campos — nunca un canal distinto como voz o
   chat de soporte, ver `sixcoin/wallet.py`.
3. `approve_and_sign(...)` firma exactamente lo revisado; cualquier
   alteración posterior invalida la firma (`tests/test_wallet_security.py`).
4. Se transmite (`mempool.accept` / RPC `POST /submit_tx`), se confirma en
   un bloque, y se verifica que el saldo del cliente aumentó exactamente
   en el monto retirado. **[DEMOSTRADO]**

Por CLI, el mismo flujo es `wallet-send` (ver `README.md`).

## 6. Verificar que cada nodo rechaza una emisión fuera de regla

Ya demostrado extensamente, sin necesidad de pruebas nuevas:

- `tests/test_consensus.py::test_reject_excessive_coinbase` — un bloque
  cuyo coinbase reclama más de `subsidy_at_height(height) + fees` es
  rechazado con `bad-coinbase-value`.
- `tests/test_emission.py::test_excessive_reward_rejected_at_every_height` —
  lo mismo, verificado en cada altura a través de un calendario de halving
  completo minado de verdad.
- `scripts/demo_three_nodes.py` — los 3 nodos de la demo recalculan el
  supply total de forma completamente independiente y coinciden tras la
  convergencia (ver `docs/EMISSION.md` sección 5, punto 5).

**[DEMOSTRADO]** en los tres casos, en la red local de este repositorio.

## 7. Qué requeriría Rosetta/Mesh (si Coinbase lo exige)

No implementado. Si se confirma que es un requisito obligatorio (ver
`docs/EXCHANGE_LISTING_STATUS.md` sección 2, marcado **[PENDIENTE]** de
verificar contra la documentación oficial de Coinbase), el trabajo
consistiría en:

- Empaquetar un nodo de este proyecto y un servidor REST que implemente la
  Data API (lectura: bloques, balances, UTXOs — ya existen como RPC propio,
  habría que traducir el formato) y la Construction API (construcción y
  envío de transacciones — ya existe como lógica en `sixcoin/wallet.py` y
  `transaction.py`, habría que exponerla con el formato Rosetta) en un
  mismo contenedor Docker, conectando el servidor Rosetta únicamente al
  nodo de ese contenedor (regla explícita de Coinbase: no se permite un
  servicio externo que preprocese datos).
- No se estimó el esfuerzo de esta traducción de formato; es trabajo de
  desarrollo nuevo, no algo que ya exista en este repositorio.
  **[PENDIENTE]**

## 8. Resumen de lo que sí corrió y lo que no

| Capacidad | Estado |
|---|---|
| Sincronizar un nodo nuevo (red local) | **[DEMOSTRADO]** |
| Persistir y recuperar la cadena tras un reinicio real | **[DEMOSTRADO]** |
| Detectar depósitos y contar confirmaciones | **[DEMOSTRADO]** |
| Reorg elimina un depósito de baja confirmación | **[DEMOSTRADO]** (como advertencia, no como falla) |
| Retiro de punta a punta con revisión humana | **[DEMOSTRADO]** |
| Rechazo de emisión fuera de regla, por nodo | **[DEMOSTRADO]** |
| Sincronización/latencia contra una red pública real | **[PENDIENTE]** (no existe esa red) |
| Implementación Rosetta/Mesh | **[PENDIENTE]** (no construida) |
| Profundidad de confirmación "segura" para producción | **[PENDIENTE]** (depende de datos de una red real que no existe) |
