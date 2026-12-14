# Guía para un operador externo de la testnet pública de SixCoin

Para alguien que nunca vio este repositorio y quiere correr un nodo real de
`testnet-v1`, con monedas de prueba sin ningún valor. Si llegaste acá desde
un link, nada de lo que mina esta red vale dinero real -- ver
`README.md` y `docs/ROADMAP_PENDING.md` para el estado completo del
proyecto antes de invertir tiempo.

**Importante: esta guía describe cómo correr tu propio nodo contra el
génesis oficial de `testnet-v1` que el proyecto distribuya -- todavía no
hay una red pública de verdad corriendo 24/7 en ningún servidor del
proyecto.** Mientras eso no exista, seguí estos pasos coordinando
directamente con el operador que te pasó el `genesis.json` y su dirección
pública.

## 1. Requisitos

- Python 3.12 o más nuevo.
- Un puerto TCP que puedas abrir hacia afuera (tu router, o un VPS con IP
  pública) -- ver sección 3.
- El archivo `genesis.json` oficial de `testnet-v1`, pasado por el
  operador que ya está corriendo la red (nunca lo generes vos mismo: dos
  genesis distintos son, por definición, dos redes incompatibles -- ver
  `docs/TESTNET_V1_GUIDE.md` sección 2).
- La dirección pública (`host:puerto`) de al menos un nodo ya conectado a
  la red, para usar como `--peers`.

## 2. Instalación

```bash
git clone <URL del repositorio, una vez publicado>
cd sixcoin
python -m venv .venv
source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install --require-hashes -r requirements.txt
python -m pytest tests/ -v   # opcional, pero recomendado: confirma que tu
                              # copia del código pasa las 484 pruebas antes
                              # de confiarle fondos de prueba
```

## 3. Levantar tu nodo

```bash
python -m sixcoin.cli node \
  --host 0.0.0.0 --port 19601 \
  --rpc-host 127.0.0.1 --rpc-port 19701 \
  --genesis genesis.json \
  --peers <host_del_operador_conocido>:<su_puerto> \
  --chain-store chain.json \
  --name mi-nodo-externo
```

- **Nunca expongas `--rpc-port` a la red** -- el RPC no tiene autenticación
  e incluye comandos de escritura (`/mine`, `/submit_tx`). Dejalo siempre
  atado a `127.0.0.1` (el flag de arriba ya lo hace).
- Si tu máquina está detrás de un router doméstico, necesitás redirigir
  ("port forward") el puerto P2P elegido (`19601` en el ejemplo) hacia tu
  máquina, y usar la IP pública de tu router al anunciarte a otros
  operadores.
- `--chain-store chain.json` persiste la cadena en disco -- si reiniciás
  el proceso, vuelve a sincronizar desde ahí, no desde cero.

## 4. Crear tu wallet y empezar a minar

```bash
python -m sixcoin.cli wallet-newaddress --wallet mi_wallet.json --label yo --network-profile testnet-v1
python -m sixcoin.cli wallet-mine --rpc http://127.0.0.1:19701 --address <tu_direccion> --blocks 5
python -m sixcoin.cli wallet-balance --rpc http://127.0.0.1:19701 --address <tu_direccion>
```

Protegé tu wallet con passphrase si vas a dejarla corriendo sin supervisión
(`wallet-encrypt` -- ver `README.md` sección "Wallet cifrada con
passphrase").

## 5. Qué medir, y a quién reportárselo

Si estás participando como operador externo de prueba, esto es
exactamente lo que el proyecto necesita de vos (ver
`docs/MAINNET_READINESS.md` sección 2.3 y 4.2 -- esta información es la
que falta para calibrar la dificultad real de mainnet y para justificar el
génesis oficial):

| Qué medir | Cómo | Por qué importa |
|---|---|---|
| Tiempo de sincronización inicial | Desde que arrancás tu nodo hasta que `/info` reporta el mismo `tip_height` que el resto de la red | Nunca se midió con una cadena de tamaño realista -- hoy solo se probó con un puñado de bloques |
| Tiempo real entre bloques, tuyo y de otros | Mirar los timestamps de `/info` o del explorador a lo largo de varias horas | Compara contra la tabla de escenarios de `docs/MAINNET_READINESS.md` -- la única forma de saber si la dificultad está bien calibrada es con datos reales, no con la proyección de esta sesión |
| Reconexión tras una caída de tu nodo o de tu internet | Reiniciá tu proceso o cortá tu conexión un rato, fijate si reconecta solo | `P2PNode.connect_with_retry()` ya lo maneja en teoría (`tests/test_p2p_resilience.py`), pero nunca se probó con una caída de red real, no simulada |
| Persistencia tras reinicio | Reiniciá tu proceso del nodo, confirmá que tu saldo y el `tip_height` son los mismos antes y después | Ya demostrado en loopback y en la corrida real PC+celular (`docs/CROSS_MACHINE_TEST_PLAN.md`), pero nunca con una cadena de más de ~15 bloques |
| Qué hardware usaste para minar, y cuántos bloques encontraste vos vs. el resto | Anotalo vos mismo | Es el dato real que falta para la tabla de escenarios de hashrate -- hoy esa tabla usa una sola laptop de desarrollo como piso, no datos de operadores reales |

Reportale estos datos al operador que coordinó tu acceso a la red (por
ahora, de forma manual/informal -- no existe todavía un canal oficial de
reporte automatizado).

## 6. Qué NO esperar todavía

- Esta red **no tiene valor monetario**. No se va a canjear por nada.
- No hay garantía de que esta red siga corriendo de forma continua, ni de
  que la cadena no se reinicie con un génesis nuevo mientras el proyecto
  sigue en esta fase de pruebas.
- No hay soporte 24/7 ni SLA de ningún tipo.
- Participar acá no te da ningún derecho sobre un futuro lanzamiento de
  mainnet.
