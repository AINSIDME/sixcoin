# Guía del piloto cerrado de SixCoin -- para cada operador invitado

Gracias por participar. Esto es un piloto técnico cerrado, con monedas de
prueba **sin ningún valor monetario**, sobre una red privada que todavía
no es pública. Seguí los pasos en orden; al final hay qué reportar y cómo.
Deberías poder hacer todo esto sin ayuda en vivo -- si te trabás en algún
paso, anotalo igual (sección 6) y seguí al siguiente si podés, o avisá.

## 0. Antes de empezar

- Python 3.12 o más nuevo instalado.
- El paquete `sixcoin-pilot-v1-<commit>.zip` y el archivo
  `SHA256SUMS-pilot-v1.txt`, los dos recibidos por el canal que coordinaste
  con quien te invitó.
- El `genesis.json` de la red del piloto, y la dirección de al menos un
  nodo ya conectado (te los pasa quien coordina el piloto).

## 1. Verificar que el paquete no fue alterado

```bash
unzip sixcoin-pilot-v1-<commit>.zip -d sixcoin-pilot
cd sixcoin-pilot
python ../verify_release.py --manifest ../SHA256SUMS-pilot-v1.txt --root .
```

(Si no tenés `scripts/verify_release.py` aparte, está incluido dentro del
zip en `scripts/verify_release.py` -- usalo desde ahí.) Tiene que decir
`OK: all files match the manifest`. Si no coincide, **no sigas**: avisá a
quien coordina el piloto antes de instalar nada.

## 2. Instalar y correr las pruebas

```bash
python -m venv .venv
source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install --require-hashes -r requirements.txt -r requirements-dev.txt
python -m pytest tests/ -v
```

Deberían pasar **484 pruebas**. Si alguna falla en tu máquina, anotalo
(sección 6) -- es justamente el tipo de dato que este piloto necesita.

## 3. Levantar tu nodo y sincronizar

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
(`19701`) a la red** -- dejalo siempre en `127.0.0.1`.

## 4. Wallet, minería, y una transacción de prueba

```bash
python -m sixcoin.cli wallet-newaddress --wallet mi_wallet.json --label <tu-alias> --network-profile testnet-v1
python -m sixcoin.cli wallet-mine --rpc http://127.0.0.1:19701 --address <tu_direccion> --blocks 5
python -m sixcoin.cli wallet-balance --rpc http://127.0.0.1:19701 --address <tu_direccion>
```

Coordiná con otro operador del piloto para mandarle una transacción chica
y confirmar que la recibe (y viceversa):

```bash
python -m sixcoin.cli wallet-send --rpc http://127.0.0.1:19701 --wallet mi_wallet.json \
  --frm <tu_direccion> --to <direccion_del_otro_operador> --amount 100000000 --fee 1000
```

## 5. Reiniciar el nodo, y probar una desconexión real

- **Reinicio**: matá el proceso del nodo (`Ctrl+C`) y volvé a levantarlo
  con el mismo `--chain-store chain.json`. Confirmá que tu saldo y
  `tip_height` son los mismos antes y después.
- **Desconexión real**: si podés, cortá tu conexión a internet un rato
  (o cerrá el nodo del otro operador un rato) y fijate si tu nodo se
  reconecta solo cuando vuelve la conexión, y cuánto tarda.

## 6. Reportar tu resultado

Copiá `docs/PILOT_RESULT_EXAMPLE.json` (incluido en el zip) a
`pilot_results/operator-<tu-alias>.json` y completá cada campo según lo
que de verdad te pasó -- ver `docs/PILOT_RESULT_SCHEMA.md` para el
significado exacto de cada uno. Mandá ese archivo de vuelta por el canal
que coordinaste. No hace falta que todo haya salido bien: un reporte
"me trabé en el paso X" es tan útil como uno que llegó hasta el final.

## 7. Qué no esperar

- Esta red **no tiene valor monetario** y puede reiniciarse (nuevo
  génesis) mientras el proyecto siga en esta fase.
- No hay soporte 24/7.
- Participar acá no implica ningún compromiso sobre un futuro lanzamiento
  de mainnet.

Gracias por el tiempo -- cualquier duda, el canal de contacto es el mismo
por el que recibiste esta guía.
