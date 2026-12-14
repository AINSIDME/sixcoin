# Plan del piloto cerrado: 3-5 operadores independientes

Fecha: **2026-12-14**. Estado: **preparado, no iniciado** -- nadie fue
invitado todavía, nadie recibió el código. Esto describe exactamente qué
se armó y qué falta de vos para arrancar de verdad.

**Decisión 2026-12-14**: empezar escalonado, no con los 3-5 de una. Ver
sección 9 (orden de invitación) y sección 10 (qué tenés que preparar vos,
como coordinador, antes de que el primer operador pueda conectarse de
verdad desde otra red). El dato que más importa ahora: si alguien puede
instalar y sincronizar siguiendo solo la guía, desde una red distinta a
la tuya -- todavía nunca se probó eso específicamente (la corrida real
del 2026-12-14, PC+celular, fue en la misma Wi-Fi).

## 1. Qué es, y qué no es

- **Cerrado**: solo las personas que vos invites explícitamente, no una URL
  pública. El código **no se publica** en ningún lado -- se distribuye de
  forma privada (ver sección 2) a cada operador.
- **Solo monedas de prueba** (`testnet-v1`), sin ningún valor monetario,
  igual que el resto del proyecto hasta hoy.
- **Solo datos técnicos**: lo que se recolecta (sección 4) es tiempos,
  pasos completados, y descripciones de hardware -- nunca información
  personal de los operadores más allá de un alias que ellos mismos eligen.

## 2. Versión exacta del piloto

**Actualizado tras un ensayo real de la guía (sección 7): el tag
`pilot-v1` tenía un bug real -- se creó un commit antes de que
`docs/PILOT_OPERATOR_GUIDE.md` y los archivos que acompañan existieran,
así que ese zip específico no los incluía. Se reemplaza por `pilot-v2`.**

- **Commit**: ver `git log -1 pilot-v2` (rama `master`, ya revisado en
  `docs/PUBLISH_REVIEW.md`).
- **Tag local**: `pilot-v2` (`git tag -l -n1 pilot-v2`), creado para que
  todos los operadores reciban exactamente el mismo código, identificable
  sin ambigüedad. `pilot-v1` queda como registro histórico del primer
  intento, no se usa para distribuir nada.
- **Paquete listo para distribuir** (regenerado y reverificado hoy tras el
  ensayo, **no enviado a nadie**):
  - `dist/sixcoin-pilot-v2-<commit>.zip` (`git archive` del tag
    `pilot-v2`).
  - `dist/SHA256SUMS-pilot-v2.txt` -- hash SHA-256 de cada archivo,
    generado **desde el contenido real del zip** (extraído a un
    directorio temporal y hasheado desde ahí, no desde el repositorio de
    trabajo, para que el manifiesto coincida exactamente con lo que un
    operador recibiría).
  - Verificado con `scripts/verify_release.py` contra ese mismo zip
    extraído: **`OK: all files match the manifest`**. Cada operador puede
    correr el mismo chequeo contra lo que reciba, antes de instalar nada.
- `dist/` y `pilot_results/` ya están en `.gitignore` -- son artefactos de
  distribución y datos de operadores reales, no código versionado.

## 3. Guía e invitación

- **Guía paso a paso para cada operador**:
  `docs/PILOT_OPERATOR_GUIDE.md` -- instalar, verificar hashes, correr los
  tests, levantar el nodo, sincronizar, minar, mandar una transacción de
  prueba, reiniciar el nodo, y reportar resultados. Pensada para que la
  sigan solos, sin ayuda en vivo.
- **Invitación corta**: `docs/PILOT_INVITATION_DRAFT.md` -- lista para tu
  revisión, **no enviada a nadie todavía**.

## 4. Qué se mide, y cómo

`docs/PILOT_RESULT_SCHEMA.md` define el formato exacto que cada operador
llena (`pilot_results/operator-<id>.json`, plantilla en
`docs/PILOT_RESULT_EXAMPLE.json`). `scripts/pilot_results.py` agrega todos
los archivos de esa carpeta y resume:
- cuántos operadores completaron cada paso (embudo de instalación ->
  sincronización -> minería -> envío -> recepción -> reinicio),
- dónde se trabó cada uno que no terminó, con su propia descripción,
- tiempo de sincronización inicial (mínimo/mediana/máximo),
- si la reconexión automática funcionó tras una desconexión real,
- si volvieron a usar la red más de una vez,
- cuántos bloques encontró cada uno (dato real de concentración de
  minería, no estimado).

Probado hoy con datos sintéticos (nunca datos reales todavía) --
`tests/test_pilot_results.py`, 3 pruebas, **pasan**: confirma que el
agregador cuenta bien el embudo de pasos, identifica correctamente dónde
se traba cada operador, calcula min/mediana/max de tiempos de
sincronización, mide la tasa de reconexión automática, y calcula el
porcentaje de bloques por operador. **[DEMOSTRADO]** el mecanismo del
agregador; **[PENDIENTE]**, por definición, cualquier dato real hasta que
haya operadores de verdad.

## 5. Qué mediciones de minería ya están listas (sección 3 del pedido)

Ver `docs/MAINNET_READINESS.md` sección 2 (actualizada hoy con una
investigación más profunda) para: por qué el ensayo anterior dio ~22s en
vez de 600s, medición real de hashrate agregado con contención de CPU real
(no solo escalado lineal asumido), y una recomendación provisional de
dificultad inicial con sus supuestos explícitos.

## 6. Qué falta para arrancar de verdad

1. **Tu aprobación explícita para invitar a 3-5 personas concretas** --
   todavía no se invitó a nadie.
2. **Decidir el canal de distribución del código** a cada operador (email
   con el zip adjunto, un link privado de descarga, un repositorio de
   GitHub privado con acceso restringido -- cualquiera sirve, pero es tu
   decisión, no una que el código resuelva solo).
3. **Tu revisión y aprobación del texto de invitación**
   (`docs/PILOT_INVITATION_DRAFT.md`) antes de mandarlo.

Nada de esto se ejecutó. Todo lo de arriba (paquete, hashes, guía,
invitación, mecanismo de medición) está listo para el momento en que
decidas avanzar.

## 7. Ensayo real de la guía como operador nuevo, y 6 correcciones aplicadas

Antes de invitar a nadie, se probó la guía siguiendo exactamente sus
propios pasos (no asumiendo que funcionan). Apareció un reporte detallado
de un ensayo como "operador nuevo" con 6 problemas concretos; cada uno se
verificó de verdad contra el código (no se tomó como cierto sin chequear)
y se corrigió:

1. **`unzip` no existe en PowerShell** -- la guía ahora tiene el comando
   equivalente de Windows (`Expand-Archive`) como opción principal, con
   `unzip` para Mac/Linux.
2. **El tag `pilot-v1` se creó un commit antes de que
   `docs/PILOT_OPERATOR_GUIDE.md`, `docs/PILOT_RESULT_EXAMPLE.json` y
   `docs/PILOT_RESULT_SCHEMA.md` existieran** -- confirmado revisando el
   contenido real del zip (`docs/PILOT*` no aparecía en el listado).
   Reemplazado por `pilot-v2` (sección 2).
3. **`wallet-balance` y `wallet-send` sin `--network-profile testnet-v1`
   fallan** con `ValueError: invalid address version byte` (el default de
   la CLI es `local-dev`) -- confirmado: ambos subcomandos sí aceptan ese
   flag (`sixcoin/cli.py`), simplemente no estaba en los comandos de
   ejemplo de la guía. Corregido en ambos.
4. **Saldo total vs. gastable, por madurez de coinbase**: confirmado con
   una corrida real (`testnet-v1`, `coinbase_maturity=10`) -- después de
   minar 11 bloques, `wallet-balance` mostró `600.00000000 coins` (saldo
   total, incluye recompensas todavía no gastables), y una transacción de
   1 moneda se firmó y confirmó sin problema (usó 1 UTXO de 50 monedas ya
   madura). La guía ahora explica la diferencia y documenta el prompt
   `[y/N]` y cómo seguir `tip_height` por `/info` mientras `wallet-mine`
   está en silencio.
5. **Recorrido solitario reproducible** (sin coordinador): agregado como
   sección 3B de la guía, y **verificado de punta a punta hoy, de verdad**
   -- ver el detalle completo abajo.
6. **Instalación no es offline**: aclarado explícitamente en la sección 0
   de la guía (necesita acceso a PyPI durante `pip install`).

### Verificación real del recorrido solitario (2026-12-14)

Corrida completa con un script de un solo proceso (para evitar el
problema de lanzamientos duplicados que apareció en un intento anterior
con comandos de PowerShell separados -- ver nota abajo), reproduciendo
exactamente los pasos 1, 3B, 4 y 5 de la guía:

```
2 direcciones nuevas (testnet-v1) -> genesis propio -> nodo sin --peers
-> minar 11 bloques: 94.4s reales (variación real de PoW, no siempre
   los ~22s/bloque de la calibración de un solo bloque)
-> wallet-balance (direccion que minó): 60000000000 (600.00000000 coins) -- saldo TOTAL
-> wallet-send 1 coin + fee 1000: usó 1 UTXO de 50 coins ya madura -> broadcast OK
   (confirma que 11 bloques alcanza exactamente para que la recompensa
   del génesis +dos primeros bloques minados ya esté madura, con
   coinbase_maturity=10)
-> minar 1 bloque de confirmación: 22.0s
-> wallet-balance (dirección destino): 100000000 (1.00000000 coins) -- correcto
-> reinicio real del proceso del nodo (terminate + relanzar con el mismo chain.json):
   tip_height=12 y tip_hash idénticos antes y después -- PERSISTENCE OK
```

**[DEMOSTRADO]** los seis puntos de arriba, con comandos y salidas reales,
no solo revisados por inspección de código.

Nota sobre un intento anterior: lanzar el nodo y la minería como llamadas
de PowerShell/Bash separadas produjo procesos duplicados (dos nodos
intentando el mismo puerto) -- el mismo tipo de problema ya documentado
en `docs/CROSS_MACHINE_TEST_PLAN.md` con los lanzamientos por SSH a
Termux. Se resolvió igual que ahí: un único script que hace todo el
recorrido en un solo proceso, en vez de varios comandos de fondo
encadenados.

## 8. Paquete `pilot-v2` regenerado y reverificado

Tras aplicar las 6 correcciones, se repitió el proceso completo de
`docs/PUBLISH_REVIEW.md` sección 5: nuevo tag (`pilot-v2`, commit
`ed7844c`), nuevo `git archive` (`dist/sixcoin-pilot-v2-ed7844c.zip`,
222 KB, 83 entradas incluidas las 7 que faltaban en `pilot-v1`),
manifiesto SHA-256 regenerado desde el contenido real del zip extraído
(76 archivos -- no desde el repositorio de trabajo), y
`scripts/verify_release.py` corrido contra esa extracción:
**`OK: all files match the manifest`**.

Además, se repitieron **con PowerShell real, no solo revisando el
texto**, los comandos exactos que la guía le pide a un operador de
Windows en la sección 1 (`Expand-Archive`, `verify_release.py` con las
rutas relativas tal como quedaron escritas, `mkdir pilot_results`):
confirmado que `Expand-Archive` extrae bien, que
`python scripts\verify_release.py --manifest ..\SHA256SUMS-pilot-v2.txt
--root .` corre sin ajustar nada y devuelve `OK`, y que los 5 documentos
`docs/PILOT_*` están presentes en la extracción real. **[DEMOSTRADO]**
de punta a punta, con el paquete final, no con una versión intermedia.

**Aclaración importante sobre la verificación de hoy**: lo que se
confirmó de forma independiente fue la integridad del paquete (hashes,
presencia de los documentos) -- la corrida completa de punta a punta y
los 487 tests siguen siendo el resultado reportado en esta conversación,
no algo verificado por una tercera parte todavía. No se conflacionan
ambas cosas en ningún lado de este documento.

## 9. Orden de invitación: escalonado, no los 3-5 juntos

Decisión 2026-12-14: arrancar con **un solo operador de confianza, con
Windows, en una red distinta a la tuya** (no la misma Wi-Fi que usaste en
la corrida PC+celular del 2026-12-14 -- esa ya probó LAN, lo que falta es
internet real). Ese operador sigue `docs/PILOT_OPERATOR_GUIDE.md`
sección 3A sin ayuda en vivo. Criterio de éxito para pasar a la fase 2:

1. **Sincronización** -- su nodo llega al mismo `tip_height`/`tip_hash`
   que el tuyo.
2. **Transferencia** -- una transacción de prueba entre los dos se
   confirma y el saldo queda correcto en ambos lados.
3. **Reinicio** -- su nodo (o el tuyo) se reinicia y el estado se
   mantiene.

Si los tres se cumplen, recién ahí se suman los otros dos operadores
(hasta completar 3, con la opción de llegar a 5 si hace falta más dato).
Si alguno falla, se corrige antes de sumar a nadie más -- el mismo
principio que ya se aplicó al encontrar y arreglar los 6 problemas de la
sección 7, pero ahora con una persona real en vez de un ensayo propio.

**Elegir a esa persona y pasarle el paquete sigue siendo tu decisión y tu
acción** -- no tengo forma de contactar a nadie por vos.

## 10. Qué tenés que preparar vos (coordinador) antes de que el primer operador pueda conectarse

La corrida real anterior (PC + celular) fue sobre la misma red Wi-Fi
doméstica -- no necesitó alcanzar tu máquina desde fuera de tu red. Un
operador en **otra red** sí necesita eso. Checklist, basado en lo que ya
se aprendió resolviendo el mismo problema la vez pasada
(`docs/CROSS_MACHINE_TEST_PLAN.md` secciones 1 y 6):

1. **Redirigir ("port forward") el puerto P2P elegido** (ej. `19601`) en
   tu router doméstico hacia tu máquina -- sin esto, nadie de otra red
   puede llegar a tu nodo, sin importar qué más se configure. Esto es
   nuevo respecto a la corrida anterior (ahí no hizo falta).
2. **Tu IP pública** (buscá "cuál es mi ip" en cualquier buscador, o
   `curl ifconfig.me`) es el `--host` que le vas a pasar al operador para
   su `--peers` -- no tu IP local (`192.168.x.x`), esa solo sirve dentro
   de tu propia red.
3. **Regla de firewall de Windows para el puerto P2P**, si tu perfil de
   red sigue bloqueando entrantes -- la vez pasada esto se resolvió
   cambiando el perfil de la Wi-Fi de "Public" a "Private" (ya quedó así,
   no hace falta tocarlo de nuevo) y agregando una regla temporal para el
   puerto, que después se borró. Para esta nueva corrida hay que agregar
   de nuevo una regla para el puerto P2P que seleccione (podés confirmar
   que funciona pidiéndole al operador, antes de instalar nada, que haga
   un `Test-NetConnection <tu IP pública> -Port <puerto>` desde su lado).
4. **Nunca redirigir el puerto RPC** (el de `wallet-balance`/`wallet-mine`
   /etc.) -- ese se queda siempre en `127.0.0.1`, solo el puerto P2P se
   expone.
5. **Generar el `genesis.json` de esta red** (una sola vez, con
   `--network-profile testnet-v1`) y tenerlo listo para pasárselo al
   operador junto con el paquete -- sección 2 de
   `docs/TESTNET_V1_GUIDE.md` para por qué nunca se regenera.
6. **Tu propio nodo corriendo** con `--host 0.0.0.0` (para aceptar
   conexiones entrantes, no solo `127.0.0.1`) y el mismo puerto que
   redirigiste, antes de que el operador intente conectarse.

Nada de esto se hizo todavía -- es la preparación que falta de tu lado
antes de que el operador de la sección 9 pueda siquiera intentar el
paso 3A de la guía.
