# Plan del piloto cerrado: 3-5 operadores independientes

Fecha: **2026-12-14**. Estado: **preparado, no iniciado** -- nadie fue
invitado todavía, nadie recibió el código. Esto describe exactamente qué
se armó y qué falta de vos para arrancar de verdad.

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

- **Commit**: `71b0159` (rama `master`, ya revisado en
  `docs/PUBLISH_REVIEW.md`).
- **Tag local**: `pilot-v1` (`git tag -l -n1 pilot-v1`), creado para que
  todos los operadores reciban exactamente el mismo código, identificable
  sin ambigüedad.
- **Paquete listo para distribuir** (generado y verificado hoy, **no
  enviado a nadie**):
  - `dist/sixcoin-pilot-v1-71b0159.zip` (`git archive` del tag `pilot-v1`,
    202 KB, 69 archivos de código/documentación).
  - `dist/SHA256SUMS-pilot-v1.txt` -- hash SHA-256 de cada uno de esos 69
    archivos, generado **desde el contenido real del zip** (se extrajo a
    un directorio temporal y se hasheó desde ahí, no desde el repositorio
    de trabajo, para que el manifiesto coincida exactamente con lo que un
    operador recibiría).
  - Verificado ahora mismo con `scripts/verify_release.py --manifest
    dist/SHA256SUMS-pilot-v1.txt --root <zip extraído>`: **`OK: all files
    match the manifest`**. Cada operador puede correr el mismo chequeo
    contra lo que reciba, antes de instalar nada.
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
