# Revisión de publicación en GitHub (preparación, no ejecución)

Fecha: **2026-12-14**. Commit revisado: `daa1f74` (rama `master`, nunca
pusheada a ningún remoto). Este documento es la entrega concreta de la
sección 1 del pedido: qué se publicaría, qué se excluiría, la comparación de
licencias, la comparación de cuenta/organización de GitHub, y una versión
identificable para revisión. **No se publicó nada** — esto queda para tu
aprobación explícita y separada.

## 1. Auditoría de secretos e historial

Comandos corridos realmente sobre este repositorio, commit `daa1f74`:

```bash
git grep -il "<nombre-real>|<apellido-real>|gmail|@gmail" -- .
git log --all -p | grep -c "<apellido-real>"            # 0
git log --all -p | grep -c "<nombre-real><apellido-real>"    # 0
git log --all --format='%an <%ae> / %cn <%ce>' | sort -u
git log --all --name-only --pretty=format: | sort -u | grep -iE "wallet\.json|genesis\.json|\.key$|private|secret|\.pem$|chain\.json"
```

Resultados:

- **Identidad real del dueño del proyecto: cero coincidencias** en el árbol
  de trabajo actual y en el historial completo (`git log --all -p`). Todos
  los commits (9 de 9) tienen autor/committer `sixcoin-dev
  <dev@example.invalid>` — esto ya se corrigió en una sesión anterior
  (`git filter-branch`, verificado con hashes de árbol idénticos antes/después)
  y el config local del repo (`git config user.name/user.email`, no el
  global) ya fuerza ese alias para cualquier commit futuro desde esta
  máquina.
- La única coincidencia de `192.168` en `docs/` es un ejemplo genérico de
  documentación (`192.168.1.x`, rango RFC1918 estándar usado como ilustración
  en `docs/CROSS_MACHINE_TEST_PLAN.md`), no una IP real de tu red. No se
  encontró ninguna IP real de la corrida real del 2026-12-14.
- **Ningún archivo de wallet, clave privada, genesis o secreto fue jamás
  rastreado por git**, en ningún commit de la historia — la búsqueda de
  arriba no devolvió ningún resultado. `.gitignore` ya excluye
  `my_wallet/`, `*.cleartext.bak`, `demo_run/`, `testnet_v1_run/`,
  `cross_machine_a/`, `cross_machine_b/`, `node*.log` y los artefactos de
  release regenerables (`SHA256SUMS`, `sbom.json`).
- No hay archivos `.env`, tokens de API, ni credenciales de ningún tipo en
  el árbol rastreado.

**Conclusión: no hace falta limpiar el historial con un filter-branch nuevo.**
El único rewrite necesario (identidad real del dueño) ya se hizo y se
verificó. Es seguro publicar el historial completo tal como está hoy.

## 2. Qué incluir y qué excluir

### Incluir (técnico, es la base de por qué este proyecto es revisable)

Todo el código (`sixcoin/`, `scripts/`, `tests/`), `requirements*.txt`,
`README.md`, y estos documentos técnicos/de seguridad:
`SECURITY_COMPARISON.md`, `THREAT_MODEL.md`, `EMISSION.md`, `TEST_RESULTS.md`,
`ROADMAP_PENDING.md`, `EXCHANGE_INTEGRATION_GUIDE.md`,
`INDEPENDENT_REVIEW_CHECKLIST.md`, `TESTNET_V1_GUIDE.md`,
`CROSS_MACHINE_TEST_PLAN.md`, `THIRD_PARTY_LICENSES.md`, y el `LICENSE`
propuesto (sección 3). Es exactamente la evidencia que un auditor o un
exchange necesitan para evaluar el proyecto por sus propios méritos —
ocultarla no reduce ningún riesgo real, solo hace el repositorio menos
creíble.

### Excluir de esta primera publicación (recomendación, no una regla de seguridad)

- **`docs/LISTING_APPLICATION_DRAFT_KRAKEN.md` y `docs/LIQUIDITY_PLAN.md`.**
  Ninguno de los dos contiene secretos. La razón para no publicarlos
  *todavía* es distinta: son contenido de **promoción/negociación de un
  activo financiero que no existe** (tokenomics, intención de listado,
  estrategia de liquidez) redactado antes de cualquier revisión legal. Un
  regulador, un exchange, o alguien de mala fe podría leer un repositorio
  público con un "borrador de solicitud a Kraken" como si fuera una oferta
  o promoción activa de un activo, no un ejercicio técnico interno — que es
  exactamente el tipo de malentendido que `docs/LEGAL_BRIEFING_ISRAEL.md`
  (sección 3 del pedido) le pide resolver a un abogado antes de que exista
  cualquier promoción pública. Mantenerlos fuera del repo público hasta esa
  consulta es la opción más conservadora, no una admisión de que hay algo
  mal en ellos.
  - **Alternativa, si preferís publicarlos igual:** son honestos y no
    prometen nada (ambos dicen explícitamente "esto no es una promesa, es
    un plan para evaluar" y "nada de esto se envió a nadie"). Si después de
    leer `docs/LEGAL_BRIEFING_ISRAEL.md` el abogado no ve un problema en
    publicarlos, no hay objeción técnica para incluirlos. Es tu decisión.
  - **Mientras tanto**, sí quedan incluidas en el repositorio local (siguen
    rastreadas por git, visibles en commits ya hechos) — la recomendación
    es no empujarlas al remoto público en el primer push, no borrarlas del
    proyecto.
- **`docs/EXCHANGE_LISTING_STATUS.md`**: tiene el mismo contenido
  informativo que el draft de Kraken pero enmarcado como autocrítica ("hoy
  no calificaría"), no como promoción — más defendible publicarlo, pero
  queda a tu criterio si preferís agruparlo con los dos anteriores.
- **`sixcoin.code-workspace`** (archivo de configuración local del editor,
  no rastreado todavía): no tiene nada sensible a simple vista, pero no
  aporta nada a un lector externo — se puede agregar a `.gitignore` en vez
  de publicarlo, o publicarlo, es indistinto.

### Cómo aplicar la exclusión sin reescribir el historial

Si decidís publicar hoy manteniendo esos dos documentos fuera del remoto
público: lo más simple es **no publicar este repositorio local directamente
por `git push`**, sino clonarlo a un directorio nuevo, borrar esos dos
archivos ahí con un commit ("remove pre-legal-review drafts from public
copy"), y pushear ese clon al remoto nuevo. El repositorio local (con todo
el historial, incluidos esos dos documentos) queda intacto como tu copia de
trabajo completa. Esto evita cualquier filter-branch nuevo y es reversible:
se pueden publicar después con un commit normal una vez resuelta la
consulta legal.

## 3. Licencia: MIT vs Apache 2.0

Dependencias de terceros revisadas en `docs/THIRD_PARTY_LICENSES.md`: todas
permisivas (MIT/BSD/Apache-2.0), ninguna copyleft — no restringen la
elección.

| | MIT | Apache 2.0 |
|---|---|---|
| Longitud / simpleza | ~20 líneas, una condición (conservar el aviso) | ~200 líneas, más formal |
| Patentes | Sin cláusula de patentes | Concesión explícita de patentes + cláusula de retaliación si alguien demanda por patentes — protección real si el proyecto atrae colaboradores o se vuelve comercialmente relevante |
| Archivo `NOTICE` | No requiere | Si se modifica el código, se recomienda un archivo `NOTICE` para avisos de cambios |
| Precedente en el género | Bitcoin Core, la gran mayoría de proyectos cripto desde-cero | Hyperledger Fabric, algunos proyectos corporativos |
| Fricción para quien lo usa/audita | Mínima | Ligeramente mayor (más texto para que un auditor legal revise) |

**Recomendación: MIT.** Tres razones concretas, no solo preferencia:

1. Este proyecto se compara explícitamente con Bitcoin en
   `docs/SECURITY_COMPARISON.md` sección 0 y usa las mismas primitivas
   criptográficas (`libsecp256k1`) — Bitcoin Core es MIT, y un revisor o
   exchange que ya conoce ese ecosistema no tiene que evaluar un esquema de
   licencia nuevo.
2. No hay código propietario de terceros ni patentes conocidas en juego
   hoy que la cláusula de patentes de Apache 2.0 estaría protegiendo — el
   beneficio real de Apache 2.0 aplica más a proyectos con muchos
   contribuyentes externos aportando tecnología propia, que no es el caso
   todavía.
3. Menos texto legal que un auditor o un abogado tiene que leer antes de
   llegar a la parte técnica/económica que de verdad importa en esta etapa.

Si en el futuro el proyecto gana colaboradores externos que aporten código
con patentes propias, reconsiderar Apache 2.0 en ese momento es razonable
— pero no es necesario hoy. El archivo `LICENSE` ya creado en la raíz del
repositorio (MIT, con el alias del proyecto como "copyright holder", no tu
nombre real) es una **propuesta**: no se publicó todavía, es parte de este
repositorio local como cualquier otro commit.

## 4. Cuenta personal vs. organización de GitHub

| | Cuenta personal existente | Cuenta nueva dedicada | Cuenta nueva + Organización de GitHub |
|---|---|---|---|
| Identidad visible públicamente | Tu perfil de GitHub existente (foto, otros repos, gráfico de contribuciones, posiblemente tu nombre real si ya lo pusiste ahí) queda linkeado al proyecto para siempre, aunque los commits ya tengan el alias `sixcoin-dev` | Un username nuevo, sin otros repos ni historial — vos elegís qué mostrar | Igual que la columna anterior, más un nombre de "proyecto" (`SixCoin`) separado del nombre de cuenta que la administra; se puede ocultar la lista de miembros de la organización |
| Esfuerzo para crear | Ninguno (ya existe) | Requiere email nuevo + verificación por teléfono de GitHub — **tenés que hacerlo vos, no puedo crear cuentas por vos** | Lo mismo que la columna anterior, más crear la organización desde esa cuenta nueva (unos minutos, sin verificación adicional) |
| Agregar un auditor externo o futuro colaborador más adelante | Posible, pero les da acceso a un repo colgado de tu cuenta personal | Igual | Más limpio: se agregan como miembros de la organización con permisos acotados por repositorio, sin tocar tu cuenta personal en ningún punto |
| Separación si el proyecto cambia de manos o se cierra | Ninguna — queda atado a tu cuenta para siempre | Se puede transferir la cuenta o sus repos | Se puede transferir la organización entera sin que nadie externo haya visto nunca una cuenta personal tuya |

**Recomendación: cuenta nueva dedicada + organización de GitHub** (tercera
columna). Ya invertiste en separar la identidad real de los commits
(`git filter-branch`, alias `sixcoin-dev`); publicar desde tu cuenta
personal existente deshace gran parte de ese trabajo, porque el perfil de la
cuenta que hace `git push` es público en GitHub con o sin alias en los
commits. Pasos que te corresponden a vos (no puedo hacerlos por vos: GitHub
exige verificación por teléfono):

1. Crear un email nuevo, dedicado al proyecto (no tu email personal existente).
2. Crear una cuenta de GitHub nueva con ese email y un username acorde al
   alias ya usado (ej. `sixcoin-dev`).
3. Desde esa cuenta, crear una organización llamada `sixcoin` (o similar) y
   el repositorio adentro.
4. Pasarme el username/organización elegidos si querés que prepare el
   `git remote add` y el primer `git push` — ese paso en sí sigue
   requiriendo tu aprobación explícita por separado, como ya se acordó.

## 5. Versión identificable para revisión

- **Commit revisado:** `daa1f74d54116d9c3dcea1d27f17eba6335bb563` (rama
  `master`, 10 commits, ninguno pusheado a ningún remoto).
- **Instalación reproducible:** `requirements.txt`/`requirements-dev.txt`
  fijan hash SHA-256 de cada paquete (directo y transitivo); `pip install
  --require-hashes` rechaza cualquier byte que no coincida. Confirmado
  corriendo la instalación limpia (ver `docs/TEST_RESULTS.md`).
- **Inventario de dependencias:** `python scripts/sbom.py > sbom.json`
  genera un SBOM formato CycloneDX 1.5 a partir de esos mismos hashes
  fijados (no de lo que esté instalado localmente). Corrido ahora mismo
  contra este commit: **10 componentes** (5 runtime, 5 solo-test — ver
  `docs/THIRD_PARTY_LICENSES.md` para la tabla completa con licencias).
- **Hashes de archivo por archivo:** `python scripts/make_release_manifest.py
  > SHA256SUMS` escribe el hash SHA-256 de cada archivo rastreable
  (`.py`, `.txt`, `.md`, `.ps1`, `.sh`) en formato `sha256sum` estándar.
  Corrido ahora mismo contra este commit: **64 archivos**. Verificable con
  `sha256sum -c SHA256SUMS` o con `scripts/verify_release.py` (que además
  revisa una firma GPG si se provee una). Ninguno de los dos archivos
  (`SHA256SUMS`, `sbom.json`) se versiona en git a propósito —
  `.gitignore` los excluye porque son derivados, regenerables en cualquier
  momento a partir del código, y deben generarse de nuevo (y, en un release
  real, firmarse) en el momento exacto de cada publicación, no quedar
  congelados desde hoy.
- **Qué falta para que esto sea un release real** (no solo un mecanismo
  local, ver `docs/ROADMAP_PENDING.md` sección "Infraestructura de
  publicación real"): firmantes de release independientes, una clave
  pública distribuida y de confianza, y un proceso de build determinista
  verificado por terceros. Nada de esto existe todavía.
