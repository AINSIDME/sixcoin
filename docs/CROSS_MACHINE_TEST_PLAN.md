# Plan de prueba entre dos máquinas reales

Estado: **listo para ejecutarse, no ejecutado todavía entre dos máquinas
físicas reales**. Todo lo de abajo corrió, y se verificó que funciona
correctamente, como dos procesos reales con TCP real sobre la IP de LAN de
esta máquina (no `127.0.0.1`, pero **ambos procesos en la misma máquina
física** -- confirmado porque ambos terminales mostraban el mismo
directorio de trabajo) -- eso confirma que la lógica de automatización es
correcta de punta a punta, incluyendo un bug real que solo apareció en esta
corrida (ver sección 5), pero **no** confirma nada específico de una red
real entre dos máquinas distintas (NAT, firewall, latencia de internet
real). Eso sigue **[PENDIENTE]** hasta que se corra así de verdad.

## 1. Qué se necesita para ejecutar esto de verdad

- **Dos máquinas** que puedan correr este repositorio con Python 3.12+
  (o al menos una copia del repo + `requirements.txt`/`requirements-dev.txt`
  instalados vía hash-lock, igual que en el resto del proyecto). Pueden ser
  dos computadoras físicas, una computadora + una VM/VPS, o dos VPS.
- **Conectividad de red real entre ambas**, específicamente: la máquina del
  operador B debe poder abrir una conexión TCP saliente hacia el puerto P2P
  elegido en la máquina del operador A. Formas típicas de lograrlo, de más
  simple a más trabajo:
  1. Ambas máquinas en la misma red local/Wi-Fi: usar la IP local de A
     (ej. `192.168.1.x`) como `--public-host`.
  2. Ambas máquinas unidas por una VPN/red mesh (ej. Tailscale, WireGuard):
     usar la IP que esa red le da a A.
  3. La máquina de A detrás de NAT/router doméstico: redirigir
     ("port forward") el puerto P2P elegido hacia la máquina de A, y usar la
     IP pública del router como `--public-host`.
- **El puerto RPC de A nunca debe exponerse a la red** -- no tiene
  autenticación e incluye `/mine` y `/submit_tx`. El script
  (`scripts/cross_machine_test.py`) ya fuerza esto: el RPC siempre se ata a
  `127.0.0.1`, pase lo que pase en `--public-host`. Solo el puerto P2P
  necesita ser alcanzable desde afuera.
- **Una forma de pasar un archivo chico (`genesis.json`, unos cientos de
  bytes) de la máquina de A a la de B, una sola vez**: email, USB, chat,
  `scp` -- lo que sea. Nunca debe regenerarse en B: el hash del genesis
  tiene que ser idéntico en ambas máquinas, byte por byte.
- **Coordinación fuera de banda entre los dos operadores** (chat, teléfono,
  estar sentados al lado): para pasarse el archivo del genesis, la
  dirección pública de A, y la dirección de depósito de B. El script no
  intenta automatizar esto -- lo imprime claramente en pantalla en cada
  paso y espera.

## 2. Si querés que yo lo ejecute directamente

No tengo una segunda máquina física ni acceso a ninguna VM/VPS por defecto.
Para correr esto yo mismo necesitaría una de estas dos cosas:

- **Acceso real a una segunda máquina** (otra computadora tuya, una VM, un
  VPS) donde pueda ejecutar comandos -- por ejemplo, acceso SSH que me
  compartas, o una sesión remota.
- **O que vos corras un lado vos mismo** (probablemente el más simple: vos
  corrés `operator-b` en tu otra máquina/dispositivo, yo te guío paso a
  paso) y me pases la salida y el `result.json` resultante para que yo lo
  valide con `compare_cross_machine_results.py`.

Decime cuál de las dos preferís y seguimos por ese camino.

## 3. Cómo correrlo

En la máquina del operador A:

```bash
python scripts/cross_machine_test.py operator-a \
    --workdir ./cross_machine_a --public-host <IP/host de A alcanzable por B> \
    --p2p-port 19601 --rpc-port 19711
```

Imprime la dirección de A, escribe `genesis.json`, te dice que lo copies a
la máquina de B, te muestra el comando exacto que B tiene que correr (con
el host/puerto ya completados), mina hasta madurar su coinbase, y espera
hasta que B se conecte. Una vez conectado, se detiene a pedir que pegues la
dirección de depósito de B (leída de la pantalla de B) -- o pasale
`--send-to`/`--send-amount` de entrada para saltear esa pausa. Envía una
transferencia confirmable, reinicia su propio proceso de nodo para probar
la recuperación real desde `--chain-store`, y escribe `workdir/result.json`.

En la máquina del operador B (ya con el `genesis.json` copiado):

```bash
python scripts/cross_machine_test.py operator-b \
    --workdir ./cross_machine_b --genesis <ruta al genesis.json copiado> \
    --peer-host <--public-host de A> --peer-port <--p2p-port de A> --rpc-port 19712
```

Imprime la dirección de depósito de B (dásela al operador A), espera a
conectarse y sincronizar, imprime su propio estado a medida que cambia, y
cuando el operador A te avise (fuera de banda) que ya terminó, apretá Enter
para que registre su estado final de la misma manera (o pasale
`--auto-finalize-after <segundos>` para una corrida desatendida/scripteada).

Con los dos `result.json` ya escritos, copiá cualquiera de los dos a la
otra máquina (o ambos a una tercera) y corré:

```bash
python scripts/compare_cross_machine_results.py <a_result.json> <b_result.json>
```

Verifica, de forma independiente de cuál se pase primero:
- que ambos lados usaron el mismo genesis (mismo `genesis_hash`)
- que ambos convergieron en el mismo tip (mismo `tip_height` y `tip_hash`)
- que la vista de A sobre el saldo de B coincide con la vista de B sobre su
  propio saldo -- la transferencia real, confirmada desde los dos lados de
  forma independiente, no solo "las cadenas coinciden"

## 4. Qué se verificó ya, y cómo

Las tres piezas (`operator-a`, `operator-b`,
`compare_cross_machine_results.py`) se corrieron como dos procesos reales
en `127.0.0.1` en esta máquina, con un tercer paso de verificación del
script de comparación:

1. **Corrida completa en loopback**: operador A minó a maduración (12
   bloques), esperó la conexión de B, envió una transferencia, confirmó el
   saldo de B desde su propio nodo, reinició su proceso de nodo de verdad y
   confirmó `tip_height`/`tip_hash` idénticos antes y después, y escribió
   `result.json`. Operador B se conectó, sincronizó hasta la misma altura y
   hash, y escribió su propio `result.json`. **[DEMOSTRADO]** (la lógica de
   automatización; no la red real entre máquinas).
2. **Bug real encontrado y corregido durante esta verificación**: la
   primera versión de `operator-b` decidía que había terminado de
   sincronizar cuando su propia altura dejaba de cambiar durante unos
   segundos ("heurística de quietud"). En la corrida real esto disparó
   demasiado pronto -- B se consideraba "listo" y cerraba su nodo mientras A
   todavía estaba minando, lo que lo desconectaba de A antes de que la
   transferencia siquiera existiera. Corregido reemplazando la heurística
   por una señal explícita: B espera a que se le diga que A terminó (Enter
   interactivo, pensado para que lo escriba la persona que opera B una vez
   que A le avisa) o, para corridas desatendidas, un `--auto-finalize-after`
   explícito en segundos -- nunca una adivinanza basada en tiempo de
   inactividad.
3. **Bug real encontrado y corregido**: `genesis_hash_of()` intentaba leer
   el bloque génesis directamente del JSON de nivel superior, pero
   `genesis-init` en realidad escribe `{"genesis": {...}, "network_profile":
   ...}` -- la clave anidada. Corregido para leer `d["genesis"]`.
   Confirmado con el `genesis_hash` real calculado por ambos lados,
   coincidiendo exactamente entre A y B en la corrida completa.
4. **Camino de comparación con fallo**: se corrió
   `compare_cross_machine_results.py` contra un par de resultados que
   deliberadamente no coinciden (A le envió a una dirección descartable, no
   a la de B) y reportó correctamente el desajuste de dirección y de saldo,
   sin falso positivo.
5. **Camino de comparación exitoso**: se construyó un `result.json` de B
   editado a mano para coincidir exactamente con lo que el `result.json`
   real de A afirma, y se confirmó que el script reporta
   `CROSS-MACHINE TEST PASSED` -- válido porque la comparación es pura
   verificación de JSON sin estado, probarla con un fixture armado a mano es
   tan legítimo como probarla con dos corridas en vivo que coincidan.

Lo único que esta verificación **no** cubrió es el camino interactivo real
de "A espera que vos pegues la dirección de B" entre dos procesos
simultáneos de verdad -- se confirmó por lectura de código (es un solo
`input()`) y se evitó automatizarlo con trucos de FIFO que resultaron poco
confiables en este entorno de Git Bash sobre Windows, no por ser
especialmente riesgoso.

## 5. Corrida 2026-12-14: bug real encontrado con `operator-b` real, en dos terminales de la misma máquina

El dueño del proyecto corrió `operator-b` él mismo en una segunda terminal,
contra un `operator-a` real corriendo acá escuchando en la IP de LAN de
esta máquina (no `127.0.0.1`). Ambas terminales resultaron estar en la
misma máquina física (mismo directorio de trabajo en ambas) -- esto **no**
reemplaza la corrida entre dos máquinas distintas, que sigue
**[PENDIENTE]**, pero sí fue la primera vez que `operator-b` corrió con un
`operator-a` real externo a su propio proceso, en vez de dentro del mismo
script en loopback, y encontró un bug real que la verificación anterior
(sección 4) no había detectado:

- **Bug real**: tanto `cmd_operator_a` como `cmd_operator_b` llaman a
  `crypto.address_to_hash160()` directamente en su propio proceso (para
  calcular el saldo de la contraparte, o el propio) -- pero nunca llamaban
  a `params.apply_network_profile(args.network_profile)` en ese proceso.
  Los subprocesos de `wallet-newaddress`/`genesis-init`/`wallet-send` sí
  aplican el perfil correctamente, cada uno en su propio proceso aislado,
  lo cual ocultó el problema en la verificación anterior en loopback (que
  no había ejercitado este camino exacto hasta el final). El perfil activo
  por default al importar `sixcoin.params` es `"local-dev"`
  (`ADDRESS_VERSION_BYTE=0x3F`); al decodificar una dirección de
  `testnet-v1` (`0x7A`) contra ese perfil por default, la verificación de
  la dirección falla con `ValueError: invalid address version byte`.
  `operator-b` lo pisó justo en el último paso, después de sincronizar
  correctamente hasta la altura 12 -- el traceback real:
  ```
  File "...\sixcoin\crypto.py", line 86, in address_to_hash160
      raise ValueError("invalid address version byte")
  ```
- **Corregido** agregando `params.apply_network_profile(args.network_profile)`
  al principio de `cmd_operator_a` y de `cmd_operator_b`, antes de
  cualquier llamada directa a `crypto`.
- **Verificado**: el error exacto se había reproducido ya, por separado,
  llamando `crypto.address_to_hash160()` sobre una dirección de
  `testnet-v1` sin aplicar antes el perfil (mismo `ValueError`); aplicando
  `params.apply_network_profile("testnet-v1")` primero, la misma llamada
  funciona. Con el fix aplicado, se recuperó el estado final de ambos
  lados a mano (reiniciando cada nodo desde su `chain.json` persistido,
  con `--peers` apuntando al otro para restablecer el enlace P2P que se
  había caído por los reinicios), y `compare_cross_machine_results.py`
  confirmó `CROSS-MACHINE TEST PASSED`: altura 12 y hash de tip idénticos
  en ambos lados, y el saldo de B (5 monedas) confirmado de forma
  independiente desde el propio nodo de B y desde el nodo de A. Suite
  completa (`pytest tests/`, no toca el paquete `sixcoin/`, solo el
  script): sigue en 484/484.
- **Limitación real, ya documentada en el código**: la reconexión P2P con
  backoff (`sixcoin/p2p.py::connect_with_retry`) solo reintenta hasta el
  primer connect exitoso -- un peer que se cae después no se reconecta
  solo. Cada vez que el nodo de A tuvo que reiniciarse durante esta
  recuperación, hubo que decirle explícitamente `--peers <host B>` para
  que volviera a marcar.

Lo que esta corrida demuestra, de nuevo: la lógica de todo el flujo
funciona con un `operator-a` y un `operator-b` corriendo como procesos de
verdad, completamente separados, hablando por un socket TCP real (aunque
en la misma máquina) -- no algo que esta verificación hubiera cubierto
antes. Lo que sigue sin demostrarse es la red real entre dos máquinas
físicas distintas.
