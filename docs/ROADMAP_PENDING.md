# Pendiente antes de cualquier uso con fondos reales

Nada en esta lista está escondido en otro documento como si estuviera
resuelto. Si algo no está acá y tampoco está demostrado en
`docs/SECURITY_COMPARISON.md` o `docs/THREAT_MODEL.md`, es un olvido del
autor, no una afirmación implícita de que está cubierto.

## Custodia de claves
- `wallet.json` guarda claves privadas en texto plano. Falta: cifrado del
  archivo con passphrase (KDF: Argon2id o scrypt), o integración con
  almacenamiento del sistema operativo / HSM / billetera de hardware.
- FIDO2/WebAuthn para "cuentas administrativas": no aplica a este
  prototipo porque no existe una capa de servicio custodial con cuentas de
  administrador — es una red peer-to-peer de auto-custodia. Si en el futuro
  se construye una capa de servicio (exchange, custodio), ahí sí aplicaría
  y debería implementarse antes de manejar fondos de terceros.

## Actualizaciones de consenso / gobernanza
- No existe todavía un mecanismo de activación de cambios de consenso
  (equivalente a BIP9/versionbits de Bitcoin). La sección 3 del pedido
  original ("actualizaciones por etapas, redes con versiones mixtas") no
  está implementada: hoy, un cambio en `params.py` simplemente cambia las
  reglas para todo nodo que corra ese código, sin período de activación ni
  señalización.
- Falta mecanizar la regla "ningún cambio puede aumentar la emisión máxima"
  (ver `docs/EMISSION.md` sección 4) como una comprobación de código, no
  solo como documentación.

## Escalabilidad / capa 2
- No se evaluó ni implementó agrupación de transacciones (rollups) ni
  ningún canal de pago tipo Lightning. La pregunta "cómo recupera sus
  fondos un usuario si el operador de capa 2 se desconecta" no tiene
  respuesta porque no existe esa capa.
- No se midió throughput (tx/s), latencia p95, tiempo de sincronización de
  un nodo nuevo, ni crecimiento de almacenamiento — ver sección de pruebas
  pendientes más abajo.

## Infraestructura de publicación real
- `scripts/sbom.py` y `scripts/verify_release.py` demuestran el *mecanismo*
  (SBOM, verificación de hash, verificación de firma GPG si está
  disponible). No existe una infraestructura real de:
  - firmantes de release independientes con aprobación múltiple,
  - distribución de claves públicas de confianza,
  - un proceso de compilación determinista verificado por terceros (Guix,
    reproducible-builds.org).

## Vía poscuántica
- El esquema híbrido (ECDSA + ML-DSA-44) solo se probó en memoria, nunca
  contra fondos ya en una cadena en ejecución. Falta: un procedimiento real
  de migración ("flag day") que indique qué pasa con una dirección que
  nunca adopta el esquema híbrido, y cómo se comunica la ventana de
  migración a los operadores de nodos.
- No se evaluó SLH-DSA como alternativa/respaldo más allá de medir su
  tamaño de firma (ver `docs/TEST_RESULTS.md`).

## Pruebas no ejecutadas en esta fase
- Rendimiento bajo carga sostenida con múltiples perfiles de ancho de banda
  de nodo (sección 2 del pedido de escalabilidad).
- Partición de red sostenida con más de 3 nodos.
- Reorganizaciones profundas (>2 bloques) o adversariales coordinadas.
- Fuzzing del parser de mensajes P2P y del parser JSON de transacciones/bloques.
- Cualquier medición de descentralización real (solo tiene sentido con
  operadores independientes en una red pública).

## Auditoría
- Ninguna auditoría de seguridad externa se realizó sobre este código. Todo
  lo marcado "[DEMOSTRADO]" en los otros documentos significa "un test de
  este repositorio lo verificó", no "una tercera parte independiente lo
  revisó".
