# Bot de actualizaciones (docs/actualizaciones.html)

Este directorio soporta una tarea programada que revisa diariamente si hay
novedades reales del proyecto y, si las hay, agrega una entrada a
`docs/actualizaciones.html` (en español y hebreo) mediante el flujo normal de
PR + CI + merge. Si no hay nada nuevo, no hace nada ese día.

## Qué cuenta como novedad

1. **Commits mergeados a `master`** desde `state.json.last_checked_commit`
   que sean mejoras reales (consenso, red, minería, wallet, Rust, seguridad),
   con el mismo criterio editorial que ya tienen las entradas existentes.
   Se excluyen cambios puramente internos (CI, tests, traducciones de UI,
   chores) y cualquier cosa bajo `SIXC-Vault.html` o `docs/SIXC-Vault.html`.
2. **Hitos de red**: cuando la altura de bloque (`tip_height` de la API
   pública) cruza un múltiplo de 1000 desde `state.json.last_milestone_height`.
3. **Anuncios manuales**: cualquier archivo `.md` colocado en
   `announcements/queue/`. El bot lo toma como base real del anuncio (no
   inventa contenido más allá de lo escrito ahí), redacta la entrada, y mueve
   el archivo a `announcements/processed/` con un prefijo de fecha.

## Cómo agregar un anuncio manual

Soltá un archivo `.md` en `announcements/queue/` con el texto del anuncio en
español. La próxima corrida diaria lo recoge, lo traduce (hebreo incluido) y
lo publica en `docs/actualizaciones.html`, siguiendo el formato y tono de las
entradas existentes.

## Reglas fijas (no negociables en cada corrida)

- Nunca abre, lee ni modifica `SIXC-Vault.html`, `docs/SIXC-Vault.html` ni
  `docs/VAULT_FORMAT_SPEC.md`.
- Nunca modifica lógica de consenso, criptografía, formato de wallet o P2P
  (nada bajo `sixcoin/`, `rust/`, ni ningún `.py`/`.rs`). Solo toca
  `docs/actualizaciones.html`, `scripts/actualizaciones_bot/state.json` y
  archivos dentro de `scripts/actualizaciones_bot/announcements/`.
- Nunca hace force-push, nunca usa `--no-verify`, nunca mergea si algún check
  de CI está en rojo o sigue pendiente tras una espera razonable.
- Nunca inventa una entrada: cada una debe basarse en un commit real
  mergeado, un valor real leído de la API pública, o el contenido real de un
  anuncio puesto en `announcements/queue/`. Tono fáctico, sin exagerar.
- Nunca toca el nodo/minería en ejecución ni ejecuta transacciones reales.
- Ante la duda de si algo es "positivo"/relevante, se omite: mejor no
  publicar una entrada que publicar una dudosa o de relleno.
