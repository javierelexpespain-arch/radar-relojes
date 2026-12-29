# Radar de relojes Vinted → Telegram (gratis) — v2

Cada 10 minutos revisa anuncios nuevos de Vinted (65 búsquedas, por turnos) y te manda a Telegram
solo los que merecen la pena, con una **nota del 1 al 10**. Pulsas el enlace y se abre en tu app de Vinted.

Qué detecta:
- **Chollo**: precio ≤65 % de lo normal. Compara con la **misma referencia** (6309-8080, SNQ147, NY0040…)
  si aparece en el título; si no, con el precio normal de esa búsqueda.
- **Mal escrito**: "seico", "citzen", "tisot"… anuncios que casi nadie ve.
- **Título vago**: "old watch", "grandad watch"… por debajo de un precio bajo.
- **Lote**: "job lot watches", "watch bundle"… que mencionen buenas marcas.
- **Bajada de precio**: relojes que estaban cerca de chollo (65–85 %) y el vendedor rebaja.

Descarta mods (NH35/homage), relojes de mujer, "para piezas", correas, cajas, etc.
El radar aprende: cuantos más días funcione, más precios por referencia guarda y más preciso es.

Solo LEE anuncios públicos. No usa tu cuenta de Vinted. La compra la haces tú.

---

## 1. Crea tu bot de Telegram (2 min, desde el móvil)
1. En Telegram busca **@BotFather** → escribe `/newbot`.
2. Ponle un nombre (ej. `Radar Relojes`) y un usuario que acabe en `bot` (ej. `radar_relojes_javi_bot`).
3. BotFather te da un **token** (algo como `123456:ABC...`). Guárdalo. **No lo compartas con nadie.**
4. Abre tu bot nuevo y escríbele `hola` (para que pueda hablarte).
5. Para saber tu **chat id**: abre en el navegador
   `https://api.telegram.org/botTU_TOKEN/getUpdates`
   y busca `"chat":{"id":123456789` → ese número es tu chat id.

## 2. Súbelo a GitHub (gratis)
1. Crea cuenta en github.com (si no tienes).
2. **New repository** → nombre `radar-relojes` → **Public** (así los minutos son ilimitados y gratis) → Create.
3. **Add file → Upload files** → arrastra TODO el contenido de esta carpeta (incluida la carpeta `.github`) → Commit.
   - Si la carpeta `.github` no se sube al arrastrar: **Add file → Create new file**, nombre
     `.github/workflows/radar.yml` y pega el contenido del archivo `radar.yml`.
4. **Settings → Secrets and variables → Actions → New repository secret**:
   - `TELEGRAM_TOKEN` = el token de BotFather
   - `TELEGRAM_CHAT_ID` = tu chat id
   (Los secretos no son visibles aunque el repositorio sea público.)
5. Pestaña **Actions** → si pregunta, pulsa *I understand… enable* → elige **vinted-radar** → **Run workflow**.

La **primera vez** solo memoriza los anuncios que ya existen (para no inundarte). A partir de ahí
te llegan solo los anuncios **nuevos** que sean chollo.

## 3. Comprobar que funciona
En **Actions → vinted-radar → el último run → Scan Vinted** verás líneas como:
`[seiko automatic] median=84.7 n=80 new_checked=96`
- Si ves `could not read ... (status 403)` en todas → Vinted está bloqueando a GitHub. Usa el plan B.

## Plan B: desde tu ordenador (Windows)
1. Instala Python desde python.org (marca *Add Python to PATH*).
2. Abre `run_windows.bat` con el Bloc de notas, pega tu token y chat id, guarda.
3. Doble clic en `run_windows.bat` y deja la ventana abierta: revisa cada 10 min mientras el PC esté encendido.

## Personalizar (config.json)
- `searches`: qué buscar y precio máximo (`max_price`). Añade o quita líneas.
- `ratio_max`: 0.65 = avisa si está a ≤65 % del precio normal. Más bajo = menos avisos pero mejores.
- `min_score`: nota mínima para avisarte (5 por defecto). Súbela a 7 si te llegan demasiados.
- `watch_ratio` y `drop_min_pct`: cuándo seguir un reloj y cuánto tiene que bajar para avisarte.
- `exclude_words`: palabras que descartan un anuncio.

## Importante
- El "precio normal" es la mediana de lo que **se pide** en Vinted, no de lo que se vende. Sirve para
  detectar anuncios baratos, pero **antes de comprar revisa siempre**: fotos, código de la tapa,
  que funcione, reputación del vendedor y cuánto tiempo lleva publicado. Pásame el enlace y lo analizo.
- Las condiciones de Vinted no permiten la recogida automática de datos. Está configurado a ritmo bajo y
  sin tu cuenta, pero Vinted podría bloquearlo en cualquier momento.
- GitHub pausa las tareas programadas de un repositorio sin actividad durante 60 días; el radar guarda su
  estado en cada pasada, lo que normalmente lo mantiene activo. Si un día deja de avisar, mira la pestaña Actions.
