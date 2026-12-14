# Plan de prueba entre dos máquinas reales

Estado: **[DEMOSTRADO] ejecutado entre dos dispositivos físicos reales**
(esta PC y un celular Android, sobre la misma Wi-Fi) el 2026-12-14 -- ver
sección 6 para el detalle completo, incluyendo un bloqueador de red real
que apareció y se resolvió. Antes de esa corrida, todo lo de abajo (secciones
1-5) se había verificado solo en loopback o entre dos procesos en la misma
máquina física -- ese historial se deja tal cual, como registro de cómo se
llegó hasta acá.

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

## 6. Corrida 2026-12-14: dos dispositivos físicos reales -- PC + celular Android

Esta es la corrida real que las secciones 1-5 dejaban pendiente:
`operator-a` en esta PC (Windows), `operator-b` en un celular Android real,
cada uno con su propio proceso de Python, su propia wallet, su propio
`chain.json`, hablando por la IP de LAN de la PC sobre la misma red Wi-Fi
de casa -- ningún proceso compartido, ninguna simulación.

### Preparar el entorno en el celular (Termux)

El celular no tenía Python ni las dependencias del proyecto. Se instaló
Termux (F-Droid) y se armó el entorno ahí, lo que expuso varios problemas
reales de empaquetado específicos de Android/Termux, ninguno relacionado
con el código de SixCoin en sí:

- `coincurve` y `cryptography` no tienen wheels precompilados para
  Termux/Android en PyPI -- hay que compilarlos. `cryptography` sí estaba
  precompilado como paquete nativo de Termux (`pkg install
  python-cryptography`), evitando compilar Rust en el celular (la primera
  compilación de `maturin`, el build-backend de Rust que usa
  `cryptography` cuando se compila con pip, se cayó con `SIGABRT` --
  consistente con quedarse sin memoria compilando en un celular).
- `coincurve==21.0.0` sí requirió compilar desde cero (`cmake`/`ninja`
  nativos de Termux, más `hatchling` y `scikit-build-core` como
  build-backends de pip). En el camino apareció un bug real y específico
  de esta combinación de versiones: el hook de build de `coincurve`
  (`hatch_build.py`) espera encontrar el archivo `LICENSE` de `cffi`
  directamente en la raíz de su `dist-info`, pero la versión de `cffi`
  instalada lo entrega en una subcarpeta `licenses/` (la convención nueva
  de empaquetado, PEP 639) -- `coincurve` todavía busca en el lugar viejo.
  Se corrigió copiando el archivo a la raíz del `dist-info` **y**
  agregando la entrada correspondiente al archivo `RECORD` (necesario
  porque el chequeo de `coincurve` lee `importlib.metadata.distribution("cffi").files`,
  que se arma a partir de `RECORD`, no de un listado real del directorio).
  Esto es un parche local al entorno del celular, no un cambio al código
  de este repositorio -- no hay ningún archivo de `cffi` en este proyecto.
- El acceso remoto al celular para diagnosticar y aplicar estos parches se
  hizo por SSH real (`sshd` de Termux, paquete `openssh`), con el dueño
  del proyecto activándolo y pasando usuario/IP/contraseña una sola vez.

### El bloqueador real: Windows Firewall

Con el entorno del celular ya funcionando, la primera conexión real
`operator-b` (celular) -> `operator-a` (PC) se colgó en timeout -- tanto
TCP al puerto P2P como `ping` (ICMP) desde el celular a la PC. Diagnóstico
paso a paso:

1. Se confirmó que el puerto P2P sí estaba escuchando en `0.0.0.0` en la
   PC (`netstat`), y que la PC se conectaba a su propia IP de LAN sin
   problema (`Test-NetConnection`) -- descartando un error del lado de
   SixCoin.
2. Se revisaron las reglas de Windows Firewall: la red Wi-Fi de esta PC
   estaba clasificada como **"Public"** (`Get-NetConnectionProfile`), el
   perfil más restrictivo de Windows -- bloquea por default cualquier
   conexión entrante no solicitada, `ping` incluido.
3. Se agregó una regla de firewall acotada a un solo puerto TCP
   (`New-NetFirewallRule ... -LocalPort 19601 -Action Allow`, con
   aprobación explícita del dueño del proyecto) -- no alcanzó: la
   conexión seguía colgándose. Esto descartó que fuera solo una regla de
   aplicación faltante y apuntó a algo más amplio del perfil "Public".
4. Con aprobación explícita del dueño del proyecto, se cambió el perfil
   de esa red Wi-Fi de "Public" a "Private"
   (`Set-NetConnectionProfile -NetworkCategory Private`) -- correcto de
   todos modos, ya que es la red doméstica de confianza del dueño, no una
   red pública real. Con eso, tanto `ping` como la conexión TCP
   funcionaron de inmediato (~1-7 ms de latencia real).

Ninguno de los dos cambios (la regla de firewall, el cambio de perfil de
red) toca nada de este repositorio -- son configuración de Windows en la
máquina del dueño del proyecto, hechos con su aprobación explícita en cada
paso, y reversibles si los quiere deshacer.

### El resultado

Con la conectividad real resuelta, se corrió la prueba completa de punta a
punta entre los dos dispositivos:

- Génesis generado en la PC, copiado al celular por SFTP (dentro de la
  sesión SSH ya autorizada) -- nunca regenerado en el celular.
- `operator-a` minó hasta maduración, `operator-b` se conectó de verdad
  sobre la IP de LAN de la PC (no loopback), ambos convergieron en la
  misma altura y el mismo hash de tip.
- Se envió una transferencia real desde la PC a la dirección del celular,
  confirmada con un bloque minado.
- El saldo del celular se verificó **dos veces de forma independiente**:
  desde el nodo de la PC (viendo al celular) y desde el propio nodo del
  celular (viendo su propio saldo) -- 500000000 unidades (5 monedas) en
  ambos casos.
- Se reinició el proceso del nodo de la PC y se confirmó que el
  `tip_height`/`tip_hash` después del reinicio son idénticos a los de
  antes -- recuperación real desde `--chain-store` entre un reinicio de
  proceso real, no simulado.
- `compare_cross_machine_results.py` con los dos `result.json` reales
  (uno de cada dispositivo) imprimió `CROSS-MACHINE TEST PASSED`.

Nota operativa: durante esta corrida, tres intentos anteriores de
`operator-b` habían quedado corriendo en paralelo en el celular sin que se
notara al principio (por un problema de lectura de la conexión SSH, no del
propio comando, que hizo parecer que los primeros intentos habían
fallado al lanzarse cuando en realidad sí habían arrancado). Esto generó
un `OSError: Address already in use` real, cuyo diagnóstico (`ps aux` por
SSH) encontró y permitió matar los procesos duplicados antes de la corrida
limpia que sí se reporta arriba -- otra confirmación más de que conviene
siempre verificar el estado real de los procesos en vez de asumirlo a
partir de la salida de un solo comando.

**Precisión importante, corregida el 2026-12-14 (sección 7): la frase de
abajo que decía que esto "cierra el último punto pendiente... con
NAT real de por medio" sobrestimaba lo que se probó.** Las dos máquinas
estaban en la misma red Wi-Fi/subred local -- el tráfico nunca atravesó
el NAT del router (eso solo pasa con tráfico que entra desde *fuera* de
la red, vía un puerto redirigido), solo el firewall de Windows de por
medio, que sí era real y sí se resolvió. Sigue **[PENDIENTE]** probar con
NAT real: un operador en una red físicamente distinta, con el router de
esta PC redirigiendo el puerto hacia afuera. Ver sección 7 para el plan
de esa prueba.

## 7. Ronda 2 (planeada): NAT real, solo vos -- el celular en datos móviles, no en tu Wi-Fi

Decisión 2026-12-14: en vez de invitar a un tercero al piloto todavía,
probar primero el requisito de red real **vos solo**, usando tu propio
celular -- pero esta vez desconectado de tu Wi-Fi de casa, con datos
móviles, para que sea una red físicamente distinta de verdad (atraviesa
el NAT de tu router, no solo el firewall de Windows como la ronda 1).
Esto valida exactamente lo que le haría falta a un operador real de otra
red antes de invitar a nadie.

### Qué hace falta de tu lado (coordinador, esta PC)

1. **Port forward real** en tu router doméstico: el puerto P2P elegido
   (ej. `19601`) redirigido hacia la IP local de esta PC. Esto es nuevo
   respecto a la ronda 1 -- ahí no hizo falta porque el celular estaba en
   la misma red. Si me decís la marca/modelo de tu router te doy los
   pasos exactos; si no, el patrón general es: entrar a la IP de gestión
   del router (normalmente `192.168.1.1` o `192.168.0.1`) con usuario/clave
   de administrador, buscar "Port Forwarding" / "NAT" / "Virtual Server",
   y mapear el puerto TCP elegido hacia la IP local de esta PC.
2. **Tu IP pública actual** (no la `192.168.x.x`): `curl ifconfig.me` o
   buscar "cuál es mi ip" -- ese es el `--public-host` que necesita
   `cross_machine_test.py operator-a`.
3. **Regla de firewall de Windows para ese puerto** -- la que se agregó
   en la ronda 1 ya se borró (sección 6); hace falta una nueva para este
   intento. Puedo prepararla yo con tu aprobación, como la vez pasada.
4. **Confirmar que el puerto quedó realmente alcanzable desde afuera**
   antes de prender el celular con datos móviles -- un verificador de
   puertos externo (buscando "port checker online") contra tu IP
   pública y el puerto elegido confirma esto sin depender de que el
   celular ya esté listo.

### Qué hace falta de tu lado (celular)

1. **Desactivar el Wi-Fi del celular y confirmar que está en datos
   móviles** antes de arrancar -- si Termux sigue instalado de la ronda
   1, no hace falta reinstalar nada, pero si pasó mucho tiempo o se
   cerró la app, puede que SSH (`sshd`, puerto 8022) ya no esté corriendo
   y haya que arrancarlo de nuevo con `sshd` en Termux.
2. Con datos móviles, el celular ya no puede alcanzarme a mí por la IP
   local de antes (`192.168.1.186`) -- para seguir coordinando por SSH
   desde esta PC hace falta otra vía (ej. que vos corras los comandos en
   el celular directamente, ya que coordinar SSH *hacia* un celular en
   datos móviles desde esta PC tiene el mismo problema de NAT al revés;
   más simple: esta vez coordino solo el lado de la PC, y vos corrés los
   comandos del celular a mano siguiendo lo que te vaya pasando, en vez
   de que yo entre por SSH).

### Cómo correrlo

Mismo mecanismo que la ronda 1 (`scripts/cross_machine_test.py`), con el
`--public-host` apuntando a tu IP pública en vez de a tu IP local:

```bash
# En la PC (una vez el port forward y el firewall estén listos):
python scripts/cross_machine_test.py operator-a --workdir ./cross_machine_a2 \
  --public-host <tu IP pública> --p2p-port 19601 --rpc-port 19701 \
  --network-profile testnet-v1 --peer-timeout 7200

# En el celular (datos móviles, Termux) -- necesita el genesis.json que
# operator-a escribe en su workdir, copiado antes de arrancar:
python scripts/cross_machine_test.py operator-b --workdir ~/cross_machine_b2 \
  --genesis ~/cross_machine_b2/genesis.json \
  --peer-host <tu IP pública> --peer-port 19601 --rpc-port 19702 \
  --network-profile testnet-v1
```

(Verificado contra `cross_machine_test.py operator-a/operator-b --help`
antes de escribir esto -- `--genesis` es obligatorio del lado de B,
`--peer-timeout` solo existe del lado de A.)

### El resultado (2026-12-14): CROSS-MACHINE TEST PASSED, con NAT real

Se corrió exactamente esta prueba, con un driver propio para el lado A
(`operator-a` no es interactivo en una llamada en segundo plano: se
escribió un script equivalente que, en vez de pedir la dirección de B por
`input()`, la toma de un archivo que se fue completando una vez que B la
imprimió) y el CLI real del lado B, en Termux, con el Wi-Fi apagado y
datos móviles activos.

- **Puerto 19601 confirmado alcanzable desde afuera antes de empezar**,
  con un chequeo TCP externo real (`check-host.net`, nodo en Israel,
  conexión exitosa en 0.006s) -- no un simulador ni una suposición.
- **A** minó hasta maduración (11 bloques), **B** se conectó de verdad
  sobre la IP pública de A (`<IP_PÚBLICA_DEL_OPERADOR_A>:19601`), atravesando el NAT
  del router real (no la misma red, a diferencia de la ronda 1). Ambos
  convergieron en `tip_height=12`, mismo `tip_hash`
  (`00000157c73940d210f47a4a408075e270d294ac86f78b6d90088f78753d07ee`).
- Transferencia real de 5 monedas (`500000000` unidades) de A a B,
  confirmada con un bloque, verificada igual desde ambos nodos.
- **A** se reinició (proceso real) y recuperó `tip_height`/`tip_hash`
  idénticos desde `--chain-store`.
- **B** también se reinició (manualmente, ya que `operator-b` no incluye
  esta prueba) y recuperó el mismo `tip_height`/`tip_hash` y el mismo
  saldo (`500000000`) desde su propio `chain.json`.
- `compare_cross_machine_results.py` con los dos `result.json` reales
  imprimió `CROSS-MACHINE TEST PASSED`.
- Los dos nodos quedaron apagados al terminar (verificado con `netstat`:
  nada escuchando en 19601/19602/19711/19712).

Un problema real encontrado y resuelto en el camino: un proceso de nodo
de la **ronda 1** (misma Wi-Fi) había quedado corriendo en el celular
desde esa prueba anterior, ocupando los mismos puertos P2P/RPC
(`19602`/`19712`). El primer intento de `operator-b` en esta ronda se
chocó contra ese puerto ya ocupado (`OSError: Address already in use`
al hacer `bind()`), pero el script externo no lo notó porque igual
pudo hablar por RPC -- con el proceso viejo, no con el nuevo. Diagnóstico:
`ps aux | grep python` en Termux encontró el PID viejo; se lo mató y el
reintento conectó al primer intento. Antes de llegar a ese diagnóstico
también se verificó, con una conexión TCP cruda de prueba desde el
teléfono (`socket.create_connection`), que la ruta de red en sí
funcionaba -- lo que ayudó a descartar un bloqueo de puerto del operador
de datos móviles antes de sospechar del proceso duplicado.

**Nota importante, no corregida en el script**: el proceso viejo se
detuvo y la prueba pasó, pero `cross_machine_test.py` (y el driver
equivalente usado para A) no detectan por sí solos este caso --
`wait_for_rpc()` sólo comprueba que *algo* responde en el puerto RPC
esperado, no que sea el proceso recién lanzado. Si un proceso viejo
queda vivo ocupando esos mismos puertos, el script puede seguir adelante
creyendo que habló con el nodo nuevo cuando en realidad habló con el
viejo, sin ningún error visible. Sigue **[PENDIENTE]** agregar una
verificación real (por ejemplo, comparar el PID lanzado por `Popen`
contra el que efectivamente tiene el puerto abierto) antes de confiar en
que el RPC que responde es el del proceso recién iniciado.

Esto cierra el punto que quedaba **[PENDIENTE]** más arriba: ya hay una
prueba real con NAT real atravesado (tráfico entrando desde fuera de la
red por el puerto redirigido), no solo el firewall de Windows de la
ronda 1.
