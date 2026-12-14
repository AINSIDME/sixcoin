# Licencias de terceros (dependencias)

Inventario de cada paquete en `requirements.txt`/`requirements-dev.txt`
(ver también `scripts/sbom.py`, que genera un SBOM CycloneDX a partir de los
mismos hashes fijados) y su licencia, para apoyar la recomendación de
licencia del proyecto en `docs/PUBLISH_REVIEW.md` sección 3. Ninguna de estas
librerías se vendoriza (copia) en este repositorio — todas se instalan vía
pip con hash fijado — así que lo que aplica es la obligación de atribución de
su propia licencia, no una obligación de relicenciar este código.

Verificado contra metadata pública de cada paquete; marcado **[ESTIMADO]**
donde no se confirmó directamente contra el archivo `LICENSE` del propio
repositorio upstream (recomendado antes de publicar: re-chequear esto con el
código fuente real descargado, no solo con agregadores de metadata).

| Paquete | Licencia | Tipo | Nota |
|---|---|---|---|
| `coincurve` | MIT | Permisiva | Bindings a `libsecp256k1`; `libsecp256k1` en sí es MIT. |
| `pqcrypto` (backbone-hq) | Apache-2.0 | Permisiva, con aviso | **[ESTIMADO]** según metadata de terceros (no se abrió el `LICENSE` del repo upstream directamente). Apache-2.0 exige conservar el aviso de copyright/licencia si se redistribuye el paquete, pero no exige relicenciar el código que lo usa. |
| `cryptography` (pyca) | Apache-2.0 OR BSD-3-Clause (doble licencia, a elección del usuario) | Permisiva | Confirmado contra el propio `LICENSE`/`LICENSE.APACHE`/`LICENSE.BSD` del repo `pyca/cryptography`. |
| `cffi` | MIT | Permisiva | Dependencia de `cryptography`. |
| `pycparser` | BSD-3-Clause | Permisiva | Dependencia de `cffi`. |
| `pytest` | MIT | Permisiva | Solo desarrollo/tests, no se redistribuye con el software. |
| `pluggy` | MIT | Permisiva | Dependencia de `pytest`. |
| `iniconfig` | MIT | Permisiva | Dependencia de `pytest`. |
| `packaging` | Apache-2.0 OR BSD-2-Clause (doble licencia) | Permisiva | Dependencia de `pytest`. |
| `colorama` | BSD-3-Clause | Permisiva | Dependencia de `pytest` (solo Windows). |

## Conclusión para la licencia del proyecto

Todas son permisivas (MIT/BSD/Apache-2.0) y ninguna es copyleft (no hay
GPL/AGPL/LGPL en esta lista) — no imponen ninguna restricción sobre qué
licencia puede tener el código propio de este proyecto. La única obligación
real es conservar el aviso de copyright/licencia de cada paquete si se
redistribuyen sus binarios junto con este software (por ejemplo, en un
instalador empaquetado) — no aplica al modo de distribución actual (código
fuente + `requirements.txt` con hash fijado, cada quien instala desde PyPI).

Si se decide publicar un instalador o binario empaquetado en el futuro, antes
de hacerlo: confirmar cada licencia de esta tabla directamente contra el
`LICENSE` del repositorio upstream de cada paquete (no solo agregadores como
este documento) e incluir los avisos de copyright correspondientes junto al
paquete.
