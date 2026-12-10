# Just Flow Atlas

Página estática (GitHub Pages). `index.html` es la aplicación; `emergentes.json` lo actualiza solo una tarea semanal.

## Zonas emergentes automáticas
- `.github/workflows/emergentes.yml` corre cada lunes (y a mano desde Actions → "Actualizar zonas emergentes" → Run workflow).
- `scripts/detect_emergentes.py` consulta OpenStreetMap (oficinas, coworkings, universidades, hospitales, centros comerciales, transporte, gimnasios), agrupa por densidad y compara contra `history.json` para medir crecimiento.
- Opcional: crea un token gratis en https://www.inegi.org.mx/servicios/api_denue.html y guárdalo en Settings → Secrets and variables → Actions → New repository secret, con el nombre `DENUE_TOKEN`. Con él se mide también cuántos negocios abrieron en el último año.
- Activa en Settings → Actions → General → Workflow permissions: "Read and write permissions".

El crecimiento aparece a partir de la segunda corrida con al menos 3 semanas de diferencia (o desde la primera si usas DENUE).
