# 🎟️ Monitor de entradas con Telegram (servidor en Android con Homedroid)

Servidor en Python que vigila páginas web de eventos y te avisa por **Telegram** cuando las
entradas pasan a estar disponibles. Está pensado para ejecutarse 24/7 en un móvil Android
(probado para **Poco X3 Pro**) con [Homedroid](https://github.com/sudiptacmd/homedroid), que
convierte el móvil en un servidor doméstico **sin root ni Termux**.

- Se despliega como una app Python con los **Despliegues** de Homedroid. Homedroid instala Python en
  Alpine, crea el `.venv`, instala `requirements.txt` y arranca `main.py`. Su supervisor lo reinicia si se cae.
- Solo depende de `requests` y `beautifulsoup4`, que son Python puro.
- Los eventos se gestionan desde Telegram (`/add`, `/list`, `/remove`...).
- Los datos se guardan en SQLite **fuera de la carpeta del proyecto**, así que sobreviven a los redespliegues.
- Ofrece `GET /health` en `$PORT` para ver el estado desde el panel de Homedroid.

## 1. Preparar el móvil con Homedroid

1. Descarga e instala el APK **arm64-v8a** de Homedroid desde sus
   [releases](https://github.com/sudiptacmd/homedroid/releases). El Poco X3 Pro es ARM de 64 bits.
2. Abre Homedroid, pulsa **Start server** y apunta la dirección del panel
   (p. ej. `http://192.168.1.20:8800`) y la contraseña (**Dashboard login**).
3. Para que siga funcionando en segundo plano:
   - En Homedroid: **Settings → Battery settings → allow** y activa **Start on boot**.
   - En MIUI/HyperOS: *Ajustes → Aplicaciones → Homedroid → Ahorro de batería →* **Sin restricciones**.
     Activa también **Inicio automático**.
   - En *Recientes*, mantén pulsado Homedroid y pulsa el **candado** 🔒.
   - Deja el móvil enchufado y ventilado y, si puedes, limita la carga.

## 2. Crear el bot de Telegram

1. En Telegram abre **@BotFather** → `/newbot` → elige nombre y usuario.
2. Copia el **token** (`123456:ABC-...`). No lo subas nunca al repositorio.

## 3. Subir este proyecto a un repositorio Git

Sube esta carpeta a un repositorio propio (GitHub, GitLab…). Puede ser privado; en ese caso usa
una URL con token de solo lectura: `https://<token>@github.com/<usuario>/<repo>.git`.
También puedes subirlo como `.zip` desde el panel (despliegue de tipo *upload*).

## 4. Crear el despliegue en Homedroid

En el panel web de Homedroid → **Deploys** → nuevo despliegue:

| Campo | Valor |
|---|---|
| Name | `ticket-monitor` |
| Repository / Branch | la URL de tu repo / `main` |
| Port | `8765` (cualquiera libre de 1024 a 65535) |
| Runtime | `auto` (detecta Python por `requirements.txt`) o `python` |
| Start command | vacío (arranca `main.py`) |
| Auto-deploy | opcional: redespliega al hacer push |

**Variables de entorno** (sección *Environment* del despliegue):

| Variable | Obligatoria | Ejemplo / por defecto | Descripción |
|---|---|---|---|
| `TELEGRAM_TOKEN` | ✅ | `123456:ABC...` | Token de @BotFather |
| `TELEGRAM_CHAT_IDS` | ✅ | `123456789` | Chats autorizados, separados por comas |
| `DATA_DIR` | recomendada | `/var/lib/ticket-monitor` | Base de datos y log; por defecto `~/.local/share/ticket-monitor` |
| `CHECK_INTERVAL` | | `300` | Segundos entre comprobaciones por defecto |
| `MIN_INTERVAL` | | `30` | Intervalo mínimo permitido (no satures las webs) |
| `RENOTIFY_MINUTES` | | `0` | Repetir el aviso mientras siga disponible (0 = no) |
| `ERROR_ALERT_THRESHOLD` | | `5` | Errores seguidos antes de avisar |
| `REQUEST_TIMEOUT` | | `20` | Timeout HTTP en segundos |
| `USER_AGENT` | | Chrome Android | User-Agent de las peticiones |

`PORT` y `HOST` los pone Homedroid.

> ⚠️ No guardes datos en la carpeta del proyecto (`/srv/ticket-monitor`). Homedroid la limpia en
> cada redespliegue (`git clean -fdx`). Por eso los datos van a `DATA_DIR`.

Al desplegar, Homedroid ejecuta los tests de [.homedroid/pipeline.json](.homedroid/pipeline.json).
Si fallan, sigue funcionando la versión anterior.

### Primer arranque: conseguir tu chat ID

1. Despliega primero con `TELEGRAM_CHAT_IDS` vacío.
2. Escribe `/id` a tu bot: te responde con tu **chat ID**. Para un grupo, añade el bot al grupo;
   el ID del grupo es negativo.
3. Pon ese número en `TELEGRAM_CHAT_IDS` y **redespliega**. Recibirás
   "🟢 Monitor de entradas iniciado".

Comprueba el estado en `http://<ip-del-móvil>:8765/health` y los logs en la tarjeta del despliegue.

**¿Sigue diciendo "Chat no autorizado" después de redesplegar?** Fíjate en la última línea del
mensaje: `(vX · PID … · chats autorizados cargados: N)`.
- Si no aparece esa línea, o `N` es 0, te está contestando una versión anterior. Puede que el
  redespliegue haya fallado (revisa *Logs* y la pestaña *Pipelines*) o que quede una copia vieja
  en marcha. Pulsa **Stop server** y después **Start server** en la app Homedroid, o reinicia el móvil.
- Las variables van sin comillas (`TELEGRAM_CHAT_IDS=123456789`). Con *Replace the variables*
  marcado, escríbelas todas con su valor.
- Si en los logs aparece `409 Conflict`, hay otra copia del bot con el mismo token, por ejemplo
  en tu PC.

## 5. Uso desde Telegram

| Comando | Descripción |
|---|---|
| `/add Nombre \| URL \| filtro \| segundos` | Añade un evento (solo Nombre y URL son obligatorios; el tipo de web se detecta solo) |
| `/list` | Lista eventos con su estado (🟢 disponible, 🔴 no, ⚠️ error, ⏸️ pausado) |
| `/check [ID]` | Comprueba ahora uno o todos |
| `/pause ID` · `/resume ID` | Pausa / reanuda un evento |
| `/interval ID segundos` | Cambia la frecuencia de comprobación |
| `/remove ID` | Elimina un evento |
| `/modes` · `/status` · `/help` · `/id` | Información |

### Detección automática (por defecto)

No hace falta indicar ningún modo: con `/add Nombre | URL` el bot averigua solo cómo vigilar la
página y te contesta con lo que ha detectado (`🔎 Detectado: …`). Prueba, por orden:

1. **Clorian** (Guggenheim Bilbao y otros museos/espacios): consulta directamente las sesiones,
   aunque la web las cargue con JavaScript. Avisa también de cada sesión nueva que salga a la venta.
2. **Datos estructurados schema.org** (JSON-LD que muchas ticketeras publican para Google:
   Eventbrite, Entradas.com, Dice, muchas webs de salas y teatros…): disponibilidad de cada evento
   (`InStock`, `SoldOut`, `PreOrder`…).
3. **Botón de compra**: busca un botón activo tipo *Comprar / Buy / Reservar / Erosi*; si no lo hay,
   indica el texto que lo impide (*Agotado, Sold out, Próximamente, Agortuta…*).

El tercer campo opcional es un **filtro**: solo avisa de las sesiones que lo contengan
(`12-24 meses`, `euskera`, `17/01`; varias con `;`). Los campos tras la URL pueden ir en cualquier orden.

```
/add Baby Art | https://tickets.guggenheim-bilbao.eus/es/396-visitas-guiadas-actividades/1795-baby-art/info
/add Baby Art 12-24 | https://tickets.guggenheim-bilbao.eus/es/396-visitas-guiadas-actividades/1795-baby-art/info | 12-24 meses | 120
/add Concierto | https://web.com/evento
```

Si la respuesta dice que la página "se carga con JavaScript" y no es Clorian, esa web necesita una
integración específica (o usa `changed`).

### Modos manuales (avanzado)

Puedes forzar un modo poniéndolo tras la URL:

| Modo | Disponible cuando… | Ejemplo de patrón |
|---|---|---|
| `auto` *(por defecto)* | lo decide la detección automática | filtro opcional |
| `not_contains` | el texto **desaparece** de la página | `Agotado` (por defecto), `Sold out` |
| `contains` | el texto **aparece** | `Comprar entradas` |
| `regex` | la expresión regular encuentra coincidencia | `\d+ entradas disponibles` |
| `selector` | existe el selector CSS (opcional `selector :: texto`) | `button.buy :: Comprar` |
| `changed` | cambia el contenido de la página (o del selector indicado) | `#tickets` o vacío |
| `clorian` | alguna sesión de Clorian pasa a estar **a la venta** | filtro opcional |

```
/add Final Copa | https://web.com/final | contains | Comprar entradas | 120
/add Festival | https://web.com/fest | selector | button.buy :: Comprar
/add Web del club | https://club.com/entradas | changed
```

**Avisos que recibirás:**
- cuando un evento pasa a estar disponible;
- un recordatorio cada `RENOTIFY_MINUTES` mientras siga disponible;
- cuando se vuelve a agotar;
- si una web falla `ERROR_ALERT_THRESHOLD` veces seguidas.

## Limitaciones

- Algunas webs cargan las entradas con JavaScript (SPA) o usan colas y antibots (Ticketmaster,
  Cloudflare…). Puede que un cliente HTTP simple no vea el contenido real. En esos casos prueba
  el modo `changed` o apunta a la URL del API/JSON que usa la web (la ves en las herramientas de
  desarrollador del navegador).
- Respeta los términos de uso de cada web y no uses intervalos muy bajos.

## Desarrollo en local

```bash
pip install -r requirements.txt
python -m unittest discover -s tests -v
cp config.example.json config.json   # pon tu token
python main.py --config config.json -v
```

En local se puede usar `config.json`, que no se sube al repositorio. Las variables de entorno
tienen prioridad sobre él. Los eventos de su lista `events` se añaden al arrancar si no existen.
