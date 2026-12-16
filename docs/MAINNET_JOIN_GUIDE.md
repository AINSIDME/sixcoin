# Guía: cómo cualquiera abre su propia wallet y mina en `mainnet`

Esta red (`network_magic = sixcoin-mainnet`) se lanzó el 2026-12-15, al mismo
tiempo que se publicó este repositorio — fair launch, sin premine ni
asignación especial para nadie, ver `docs/EMISSION.md` sección 8 y
`docs/LEGAL_BRIEFING_ISRAEL.md`. El genesis se minó inmediatamente al
publicar el código para minimizar cualquier ventaja temporal de quien lo
minó primero.

## 1. El genesis es un archivo fijo, no se regenera

Todos los que quieran estar en la misma red necesitan el **mismo**
`network/mainnet_genesis.json` (byte a byte) incluido en este repo. No corras
`genesis-init` de nuevo — eso crearía una red distinta e incompatible.

El genesis paga la recompensa estándar del primer bloque (50 SIXC) a la
dirección que lo minó, igual que el genesis de Bitcoin pagó 50 BTC a la
primera dirección minera — es público, auditable, y es la única coinbase que
cualquiera puede ver fue minada antes de que el código existiera para el
resto. No hay ninguna otra reserva ni asignación especial en todo el resto
de la emisión. **[DEMOSTRADO]** (el archivo no contiene ninguna clave privada, solo
un `hash160` público).

## 2. Instalar y crear tu propia wallet

```bash
git clone https://github.com/AINSIDME/sixcoin.git
cd sixcoin
python -m venv .venv
.venv/Scripts/python -m pip install -e .   # o el equivalente de tu plataforma

# Tu propia wallet, con tu propia clave privada -- nadie más la tiene:
.venv/Scripts/python -m sixcoin.cli wallet-newaddress \
  --wallet mi_wallet.json --network-profile mainnet
```

Esto imprime tu dirección mainnet. Guardá `mi_wallet.json` vos mismo
(cifralo con `wallet-encrypt --passphrase-env` si vas a dejarlo en un disco
compartido).

## 3. Conectar tu nodo a la red

```bash
.venv/Scripts/python -m sixcoin.cli node \
  --host 0.0.0.0 --port 19901 \
  --rpc-host 127.0.0.1 --rpc-port 19902 \
  --genesis network/mainnet_genesis.json \
  --peers <ip_publica_de_un_nodo_ya_en_la_red>:19901 \
  --chain-store chain.json \
  --name mi-nodo
```

- `--peers` apunta al nodo original (dirección pública de quien lanzó la
  red). Tu nodo descarga desde ahí los bloques que le faltan vía
  `get_blocks`/`inv` y converge por trabajo acumulado — mecanismo ya probado
  en `docs/TESTNET_V1_GUIDE.md` sección 5 (igual código, otro perfil de red).
  La IP pública actual de un nodo semilla no se publica en este documento
  (cambia con el tiempo, y depende de un ISP residencial) — pedila abriendo
  un issue en el repositorio.
- Si tu propio puerto `19901` también va a aceptar conexiones de terceros,
  necesitás reenviarlo en tu router, igual que se hizo acá.

## 4. Minar con tu propia dirección

```bash
.venv/Scripts/python local_mining/continuous_mine.py \
  --rpc http://127.0.0.1:19902 --address <tu_direccion_mainnet>
```

Cada bloque que ganes paga a tu dirección, no a la de nadie más.

## 5. Ver tu wallet

```bash
.venv/Scripts/python -m sixcoin.cli wallet-balance \
  --rpc http://127.0.0.1:19902 --address <tu_direccion_mainnet> \
  --network-profile mainnet
```

O una página visual propia (lectura, nunca escribe en la cadena):

```bash
.venv/Scripts/python local_mainnet_ready/wallet_dashboard.py \
  --rpc http://127.0.0.1:19902 --port 8091
# abrir http://127.0.0.1:8091/
```

(Editá la lista `WALLETS` de ese script para poner tu propia dirección en
vez de la de ejemplo.)

## 6. Importante: maduración de coinbase

Igual que Bitcoin, una recompensa de minería recién se puede gastar después
de **100 confirmaciones** (`COINBASE_MATURITY`, perfil `mainnet`). El saldo
total ya aparece en `/balance` apenas se mina; el saldo **gastable**
(`/utxos`) tarda esos 100 bloques en liberarse.

## 7. Qué NO está verificado todavía

- Sincronización real entre dos máquinas distintas específicamente sobre
  `mainnet` (sí se demostró sobre `testnet-v1`, ver
  `docs/CROSS_MACHINE_TEST_PLAN.md`, y el mecanismo de P2P es el mismo
  código, pero esta red concreta recién se lanzó).
- Más de dos nodos simultáneos.
- Nada de esto da a la moneda valor monetario real: eso depende únicamente
  de que, con el tiempo, alguien más la quiera. Ver `docs/EMISSION.md`.
