# Guía del piloto cerrado de SixCoin -- para cada operador invitado

Gracias por participar. Esto es un piloto técnico cerrado, con monedas de
prueba **sin ningún valor monetario**, sobre una red privada que todavía
no es pública. Seguí los pasos en orden; al final hay qué reportar y cómo.
Deberías poder hacer todo esto sin ayuda en vivo -- si te trabás en algún
paso, anotalo igual (sección 7) y seguí al siguiente si podés, o avisá.

Los comandos de abajo están en PowerShell (Windows) con una variante para
bash (Mac/Linux) donde cambian. Reemplazá `<commit>` por el hash exacto
que te haya pasado quien coordina el piloto.

## 0. Antes de empezar

- Python 3.12 o más nuevo instalado.
- **Conexión a internet durante la instalación** (sección 2): el paquete
  no incluye los paquetes de terceros ya descargados, así que
  `pip install` necesita poder llegar a PyPI para bajarlos (verificando
  cada uno contra el hash fijado en `requirements.txt`). No es una
  instalación completamente offline -- si tu red bloquea el acceso a
  PyPI, avisá antes de asumir que algo está roto.
- El paquete `sixcoin-pilot-v2-<commit>.zip` y el archivo
  `SHA256SUMS-pilot-v2.txt`, los dos recibidos por el canal que coordinaste
  con quien te invitó, **en la misma carpeta**.
- Si vas a sincronizar con la red del piloto (sección 3A, no la 3B): el
  `genesis.json` de esa red y la dirección de al menos un nodo ya
  conectado (te los pasa quien coordina el piloto).

## 1. Verificar que el paquete no fue alterado

**Windows (PowerShell):**
```powershell
Expand-Archive -Path sixcoin-pilot-v2-<commit>.zip -DestinationPath sixcoin-pilot
cd sixcoin-pilot
python scripts\verify_release.py --manifest ..\SHA256SUMS-pilot-v2.txt --root .
```

**Mac/Linux (bash):**
```bash
unzip sixcoin-pilot-v2-<commit>.zip -d sixcoin-pilot
cd sixcoin-pilot
python scripts/verify_release.py --manifest ../SHA256SUMS-pilot-v2.txt --root .
```

El script de verificación **ya viene adentro del zip** (en
`scripts/verify_release.py`) -- no hace falta ni esperar ningún otro
archivo aparte del manifiesto `SHA256SUMS-pilot-v2.txt`. Tiene que decir
`OK: all files match the manifest`. Si no coincide, **no sigas**: avisá a
quien coordina el piloto antes de instalar nada.

Aprovechá este paso para crear ya la carpeta donde vas a guardar tu
resultado al final (sección 6):

```bash
mkdir pilot_results
```

## 2. Instalar y correr las pruebas

```bash
python -m venv .venv
source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install --require-hashes -r requirements.txt -r requirements-dev.txt
python -m pytest tests/ -v
```

Deberían pasar **487 pruebas**. Si alguna falla en tu máquina, anotalo
(sección 7) -- es justamente el tipo de dato que este piloto necesita.
Recordá la nota de la sección 0: este paso necesita acceso a internet
para bajar los paquetes.

## 3A. Levantar tu nodo y sincronizar con la red del piloto

Seguí esto si ya tenés el `genesis.json` de la red del piloto y la
dirección de un nodo coordinador ya corriendo.

```bash
python -m sixcoin.cli node \
  --host 0.0.0.0 --port 19601 \
  --rpc-host 127.0.0.1 --rpc-port 19701 \
  --genesis genesis.json \
  --peers <host_del_nodo_conocido>:<puerto> \
  --chain-store chain.json \
  --name <tu-alias>
```

Cronometrá cuánto tarda desde que arrancás el proceso hasta que
`curl http://127.0.0.1:19701/info` muestra el mismo `tip_height` que te
confirme quien coordina el piloto. **Nunca expongas el puerto RPC
(`19701`) a la red** -- dejalo siempre en `127.0.0.1`. Seguí en la
sección 4.

## 3B. Modo solitario (sin coordinador todavía)

Si todavía no tenés un nodo coordinador para conectarte, podés probar
todo el resto de esta guía solo, contra tu propia red de prueba
descartable. **Esto no sincroniza con nadie -- es para validar que tu
instalación funciona antes de que exista un coordinador real.**

```bash
# 1. Dos direcciones propias (una para minar, otra para mandarte una
#    transacción de prueba a vos mismo)
python -m sixcoin.cli wallet-newaddress --wallet mi_wallet.json --label principal --network-profile testnet-v1
python -m sixcoin.cli wallet-newaddress --wallet mi_wallet.json --label secundaria --network-profile testnet-v1

# 2. Un génesis propio, descartable, de testnet-v1 (NO es la red del
#    piloto real -- es solo para este ensayo solitario)
python -m sixcoin.cli genesis-init --address <tu_direccion_principal> --out genesis.json --network-profile testnet-v1

# 3. Tu nodo, sin --peers, todo en 127.0.0.1 (nadie más se conecta)
python -m sixcoin.cli node --host 127.0.0.1 --port 19601 --rpc-host 127.0.0.1 --rpc-port 19701 \
  --genesis genesis.json --chain-store chain.json --name solo
```

Dejá esa terminal corriendo el nodo y seguí en otra. Confirmá que está
arriba con `curl http://127.0.0.1:19701/info` (debería mostrar
`tip_height: 0`). Después, seguí en la sección 4 usando tu propia
dirección secundaria como "la del otro operador".

## 4. Minar, entender tu saldo, y mandar una transacción de prueba

```bash
python -m sixcoin.cli wallet-mine --rpc http://127.0.0.1:19701 --address <tu_direccion> --blocks 11
```

**`wallet-mine` no muestra progreso bloque a bloque** -- se queda en
silencio hasta terminar los 11 bloques pedidos (con la dificultad actual,
~20-25s cada uno, así que puede tardar varios minutos). Para ver el
avance mientras tanto, abrí otra terminal y corré
`curl http://127.0.0.1:19701/info` (o `python -m sixcoin.cli node-info
--rpc http://127.0.0.1:19701`) de tanto en tanto -- `tip_height` va a ir
subiendo de a uno.

```bash
python -m sixcoin.cli wallet-balance --rpc http://127.0.0.1:19701 --address <tu_direccion> --network-profile testnet-v1
```

**Importante, y fácil de confundir:** este comando muestra tu saldo
**total**, que incluye monedas recién minadas todavía no gastables. Las
recompensas de minería ("coinbase") necesitan **10 confirmaciones**
(`COINBASE_MATURITY` de `testnet-v1`) antes de poder gastarse -- es la
misma regla que usa Bitcoin, para evitar gastar una recompensa que
después desaparece si tu bloque queda huérfano. Si minaste pocos bloques,
`wallet-balance` puede mostrarte un saldo mayor a cero mientras
`wallet-send` (abajo) te dice `insufficient funds: have 0, need ...` --
no es un error, es que ninguna de tus monedas maduró todavía. Minando 11
bloques como en el comando de arriba alcanza para que la recompensa del
primer bloque (incluido el génesis) ya esté madura.

Para mandar una transacción de prueba -- a otro operador si estás en el
modo 3A, o a tu propia dirección secundaria si estás en el modo 3B
solitario:

```bash
python -m sixcoin.cli wallet-send --rpc http://127.0.0.1:19701 --wallet mi_wallet.json \
  --frm <tu_direccion> --to <direccion_destino> --amount 100000000 --fee 1000 --network-profile testnet-v1
```

Esto te va a mostrar un resumen (`--- Review before approving ---`) con
el destino, monto y comisión exactos, y te va a preguntar
`Sign and broadcast this exact transaction? [y/N]` -- **revisá que el
destino y el monto sean los que querías antes de escribir `y`**; cualquier
otra respuesta (o Enter vacío) cancela sin mandar nada. Para no tener que
confirmar a mano en pruebas automatizadas existe `--yes`, pero para este
piloto confirmá a mano, es parte de lo que se está probando.

Después de que alguien mine el próximo bloque (vos mismo, si estás solo:
`wallet-mine --blocks 1`), confirmá que el saldo de la dirección destino
subió, con `wallet-balance --network-profile testnet-v1`.

## 5. Reiniciar el nodo, y probar una desconexión real

- **Reinicio**: matá el proceso del nodo (`Ctrl+C`) y volvé a levantarlo
  con el mismo comando y el mismo `--chain-store chain.json`. Confirmá
  que tu saldo y `tip_height` son los mismos antes y después.
- **Desconexión real** (solo aplica en modo 3A, con un coordinador real):
  si podés, cortá tu conexión a internet un rato (o pedile a quien
  coordina que baje su nodo un rato) y fijate si tu nodo se reconecta
  solo cuando vuelve la conexión, y cuánto tarda.

## 6. Reportar tu resultado

Copiá `docs/PILOT_RESULT_EXAMPLE.json` (incluido en el zip) a
`pilot_results/operator-<tu-alias>.json` (la carpeta que creaste en el
paso 1) y completá cada campo según lo que de verdad te pasó -- ver
`docs/PILOT_RESULT_SCHEMA.md` para el significado exacto de cada uno.
Mandá ese archivo de vuelta por el canal que coordinaste. No hace falta
que todo haya salido bien: un reporte "me trabé en el paso X" es tan útil
como uno que llegó hasta el final.

## 7. Qué no esperar

- Esta red **no tiene valor monetario** y puede reiniciarse (nuevo
  génesis) mientras el proyecto siga en esta fase.
- No hay soporte 24/7.
- Participar acá no implica ningún compromiso sobre un futuro lanzamiento
  de mainnet.

Gracias por el tiempo -- cualquier duda, el canal de contacto es el mismo
por el que recibiste esta guía.
