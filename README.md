# Eusnolia Fotografía

Aplicación Django para cotizaciones, reservas, disponibilidad, administración y galerías privadas. PostgreSQL es la base de datos principal; el frontend se sirve desde las plantillas y staticfiles de Django.

## Desarrollo local

Requiere Python 3.10 o posterior y PostgreSQL 14 o posterior.

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
Copy-Item .env.example .env
```

Configura en `.env` la contraseña de PostgreSQL y una clave Django aleatoria. Crea la base y el usuario indicados en `POSTGRES_DB` y `POSTGRES_USER`, luego ejecuta:

```powershell
python manage.py migrate
python manage.py createsuperuser
python manage.py runserver 127.0.0.1:4174
```

## Despliegue en Render

Conecta el repositorio de GitHub a Render usando el Blueprint `render.yaml`. El servicio activa despliegues automáticos por cada push; configura `DATABASE_URL` con la URL PostgreSQL de Neon y las variables `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `AWS_STORAGE_BUCKET_NAME` y `AWS_S3_ENDPOINT_URL` para R2. `AWS_S3_CUSTOM_DOMAIN` es opcional. Render proporciona `RENDER_EXTERNAL_HOSTNAME` y `PORT`; no los fijes manualmente. El build ejecuta `collectstatic` y migraciones; el servidor usa `config.wsgi:application` con dos workers y dos threads.

El superusuario permite entrar al panel en `/gestion/` con su usuario y contraseña; el acceso desde la portada se abre con `Alt+E`. Para personal no superusuario, crea un usuario Django con `is_staff` activo y asígnale un perfil `StaffAccount` con rol desde `/admin/`. Los clientes con una reserva registrada pueden iniciar sesión en `/mi-cuenta/` mediante un código OTP enviado a su correo.

Para probar Pago Móvil sin usar datos reales, ejecuta el modo aislado `config.settings_demo`: `python manage.py migrate --settings=config.settings_demo`, `python manage.py createsuperuser --settings=config.settings_demo`, `python manage.py load_demo_reservation --settings=config.settings_demo` y `python manage.py runserver 127.0.0.1:4175 --settings=config.settings_demo`. Usa una SQLite temporal, datos bancarios ficticios y correo de consola. La cita de muestra se marca `DEMO`, no se suma a ingresos y no dispara avisos. Nunca transfieras dinero a esos datos.

El portal y la portada admiten Google One Tap mediante `GOOGLE_CLIENT_ID`. En Google Cloud Console autoriza el origen exacto del sitio (por ejemplo, `http://127.0.0.1:4174` y `http://127.0.0.1:8000` en local, además del dominio HTTPS en producción) como JavaScript origins; One Tap valida el ID token en el servidor y solo acepta email verificado. No se usa ni se expone el client secret para este flujo. Un cliente se enlaza por su email Google verificado. Si no tiene teléfono, debe guardarlo en el modal de Mi cuenta; después la reserva usa los datos de perfil y no vuelve a pedir correo, teléfono ni OTP. Los canales se preseleccionan al crear perfil/reserva; una preferencia que el usuario haya guardado desactivada se conserva. El consentimiento para avisos por correo y WhatsApp puede cambiarse desde el menú lateral `Ajustes` de Mi cuenta.

Si el acceso administrativo devuelve un error `500` después de actualizar el sistema, confirma que `python manage.py migrate` se ejecutó sobre la misma base de datos que usa el servidor y revisa los registros de Django. Los usuarios antiguos que solo tenían un PIN global deben crear una cuenta Django individual; no se convierten automáticamente.

Para recibir abonos manuales por Pago Móvil, configura `PAGO_MOVIL_BANK`, `PAGO_MOVIL_PHONE`, `PAGO_MOVIL_ID`, `PAGO_MOVIL_HOLDER` y `PAGO_MOVIL_VES_PER_USD` en `.env`; la última variable expresa cuántos bolívares equivalen a 1 USD y debe mantenerse actualizada. `PAGO_MOVIL_ACCOUNT_TYPE` es opcional y `PAGO_MOVIL_ENABLED=false` desactiva temporalmente el flujo. El cliente paga y adjunta el capture del 30% en bolívares; la reserva solo se confirma cuando un administrador verifica y aprueba el comprobante. Se guarda la tasa aplicada para que la revisión sea auditable. Los comprobantes se guardan en `media/` y solo se sirven desde el panel autenticado. Docker persiste esos archivos en el volumen `payment_media`.

En desarrollo (`DJANGO_DEBUG=true`), si falta algún dato de Pago Móvil, se muestran valores ficticios para revisar el modal. El aviso indica que no se debe transferir y el servidor rechaza comprobantes mientras está activo ese modo. Con `DJANGO_DEBUG=false` no se habilita el fallback y debes configurar datos reales.

La reserva requiere verificar el correo con un código de 6 dígitos, válido por 10 minutos y con un máximo de 5 intentos, y verificar el WhatsApp con un código de 6 dígitos, válido por 5 minutos y con un máximo de 3 intentos. Además, PostgreSQL comparte límites por IP e identidad para login administrativo, solicitud/verificación de OTP y PIN de galería; ajusta sus valores mediante las variables `*_MAX_*` en `.env`. Las claves almacenadas para estos límites son HMAC y no contienen IP ni correo en claro. Para el correo, configura Resend por HTTPS como se indica abajo o, en servidores que admitan SMTP, usa `EMAIL_HOST`, `EMAIL_PORT`, `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD`, `EMAIL_USE_TLS` o `EMAIL_USE_SSL` y `DEFAULT_FROM_EMAIL`.

Las galerías aceptan imágenes JPG, PNG y WEBP de hasta 20 MB cada una y 100 MB por lote. Los álbumes se conservan permanentemente hasta que el administrador los elimine; una migración convierte las galerías existentes a este comportamiento. El portal entrega originales sin recomprimir y genera miniaturas por separado. Por defecto los archivos se guardan bajo `media/galleries/`, sin exponerlos por una ruta pública. En producción se recomienda un bucket privado S3 o Cloudflare R2. Al definir `AWS_STORAGE_BUCKET_NAME`, los FileField de Django y las galerías usan R2 automáticamente; configura además `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY` y `AWS_S3_ENDPOINT_URL`. R2 usa región `auto` y firma `s3v4`. También se admiten las variables antiguas `GALLERY_S3_*`. Bloquea el acceso público en el proveedor: los archivos privados mantienen URLs firmadas o se transmiten por rutas autenticadas. Antes de cambiar el backend a S3/R2, copia el contenido de `media/galleries/` al prefijo configurado, conservando las claves relativas `galleries/...`.

Las confirmaciones y cambios de reserva se guardan en una cola persistente. `NOTIFICATIONS_SYNC=true` (predeterminado) intenta entregar avisos despues del commit; los fallos externos se registran y no impiden guardar. Configura `NOTIFICATIONS_SYNC=false` si ejecutas `run_notification_worker` como proceso persistente. WhatsApp usa por defecto enlaces manuales, o envio automatico mediante el microservicio opcional descrito abajo; un enlace nunca cuenta como envio realizado. Solo para mantener el proveedor Meta, configura `WHATSAPP_DELIVERY_MODE=cloud`, `WHATSAPP_ACCESS_TOKEN`, `WHATSAPP_PHONE_NUMBER_ID`, `WHATSAPP_TEMPLATE_NAME` y `WHATSAPP_TEMPLATE_LANGUAGE` con una plantilla aprobada de cuatro parametros. Configura `PUBLIC_SITE_URL` para enlaces absolutos a la cuenta. El consentimiento se solicita por separado para correo y WhatsApp; sin consentimiento no se encola ningun mensaje de ese canal para el cliente.

Los avisos internos de nueva reserva se encolan para `BOOKING_ALERT_EMAIL` y `BOOKING_ALERT_WHATSAPP` al recibirse el comprobante del abono; son destinos del estudio y no dependen del consentimiento del cliente. El correo usa el backend configurado. WhatsApp usa por defecto enlaces manuales o el microservicio opcional descrito abajo; Meta solo se utiliza al configurar explicitamente `WHATSAPP_DELIVERY_MODE=cloud`. Si se dejan vacíos los destinos, no se crea el aviso de ese canal. No se envían SMS.

Al aprobarse una cita se programan recordatorios a 7 días, 48 horas, 24 horas y a las 08:00 del día de la sesión (hora de Caracas). Las reservas públicas pendientes reciben un aviso 10 minutos antes de que venza la retención del horario; un comprobante enviado cancela ese aviso. Mi cuenta permite activar o retirar el consentimiento de cada canal; la cola se reconcilia con la fecha/estado vigentes antes de enviar y cancela entregas futuras obsoletas.

El comando `python manage.py run_notification_worker` permanece disponible para despliegues que prefieran una cola asíncrona. Para consultar la cola, revisa `NotificationDelivery` en Django; las fallas permanentes se pueden reencolar con `python manage.py run_notification_worker --once --retry-failed`. `sent` significa que el proveedor aceptó el mensaje, no confirma que el destinatario lo haya leído. Los avisos de galería y recordatorios programados ya forman parte del flujo. En Render gratuito los recordatorios programados se procesan al siguiente evento entrante o sincronización que active la cola; no hace falta mantener workers pagos.

Puedes reutilizar el servidor SMTP de otro proyecto copiando sus valores de host, puerto, usuario, contraseña, TLS/SSL y remitente autorizado a estas variables; no copies credenciales al repositorio ni al código. Sin SMTP, en desarrollo local establece `EMAIL_BACKEND=django.core.mail.backends.console.EmailBackend`: Django imprimirá el correo OTP únicamente en la terminal del servidor. No uses ese backend en producción.

### Correo en Render gratuito

Render bloquea las conexiones SMTP salientes por los puertos 25, 465 y 587 en servicios gratuitos. Google One Tap y su ID de cliente permiten iniciar sesión, pero no envían los códigos de correo. Para usar Resend por HTTPS:

1. Crea una cuenta en Resend y verifica un dominio propio mediante sus registros DNS. El remitente debe pertenecer a ese dominio; el dominio de prueba de Resend solo permite envíos de prueba restringidos.
2. Crea una clave de API para envío e introdúcela directamente en Render como `RESEND_API_KEY`. No la pegues en el chat ni en el repositorio.
3. En las variables del servicio Render, establece `EMAIL_BACKEND=anymail.backends.resend.EmailBackend` y `DEFAULT_FROM_EMAIL` como un remitente del dominio verificado, por ejemplo `Eusnolia <reservas@tu-dominio.com>`. Elimina o desactiva configuraciones de TLS/SSL contradictorias.
4. Despliega y prueba un código de reserva y otro de Mi cuenta en una dirección real. Revisa los registros del servicio y el panel de Resend si falla; la aceptación de la API no garantiza la entrega final.

Los códigos, confirmaciones, avisos internos y recordatorios utilizan el mismo backend. No se envían mensajes reales hasta configurar el proveedor y el remitente.

Abre `http://127.0.0.1:4174`. El mismo servidor entrega las páginas, los archivos estáticos y la API. La portada está en `/`, el portafolio completo en `/portafolio/`, las reservas en `/reservar/`, la cuenta del cliente en `/mi-cuenta/` y el panel administrativo en `/gestion/`; cada flujo público carga su propia plantilla y JavaScript. `Gestión > Álbumes privados` permite asignar fotos a una reserva o crear una entrega manual con nombre, correo y teléfono, sin necesidad de una reserva. El cliente puede iniciar sesión por OTP con ese correo y verá el álbum en `Mis álbumes`; no se manda un aviso externo sin consentimiento. Los originales se conservan sin recomprimir y los álbumes no vencen. En móvil se puede abrir el acceso admin desde el botón de candado o dibujando una L con dos dedos; el sitio pide usuario y contraseña en el primer acceso.

En `Gestión > Ajustes`, después del primer inicio con usuario y contraseña, registra la passkey desde el teléfono. En el siguiente ingreso móvil aparecerá el botón para confirmar con el autenticador del dispositivo. El sistema operativo puede pedir huella, Face ID o el PIN de desbloqueo; la aplicación nunca recibe ni almacena datos biométricos. El botón biométrico solo se muestra en móvil y el login de escritorio permanece con usuario y contraseña. WebAuthn requiere HTTPS en producción y que `WEBAUTHN_ORIGIN` coincida exactamente con el origen público y `WEBAUTHN_RP_ID` sea su hostname sin puerto; en desarrollo local usa el origen exacto de tu servidor.

La portada, Mi cuenta y el panel administrativo permiten alternar entre tema claro y oscuro; la preferencia se conserva en el navegador. Para poblar una cuenta cliente local con dos citas, pagos y dos álbumes privados de muestra (seis ilustraciones sintéticas), ejecuta `python manage.py load_client_demo_data --client-email cliente@example.com` con `DJANGO_DEBUG=true`. El comando es idempotente y las muestras no ocupan horarios ni afectan las métricas. En Mi cuenta, `Eliminar datos de prueba` muestra una confirmación y borra solo las citas marcadas como demo de esa cuenta, junto con sus archivos.

## OTP de WhatsApp con Meta

El OTP utiliza la misma WhatsApp Cloud API que el worker de notificaciones. No usa una URL de proveedor externo. En Meta Developers/WhatsApp Manager:

1. Vincula un número de WhatsApp Business y usa un token de acceso de usuario de sistema con los permisos `whatsapp_business_messaging` y acceso a la cuenta de WhatsApp Business.
2. Crea y espera aprobación de una plantilla de categoría **Authentication**, en el idioma seleccionado, con botón **Copy code**. Meta provee el texto del código; no conviertas esta plantilla en Utility ni agregues texto libre.
3. En `.env`, configura `WHATSAPP_ACCESS_TOKEN`, `WHATSAPP_PHONE_NUMBER_ID`, `WHATSAPP_API_VERSION`, `WHATSAPP_OTP_TEMPLATE_NAME` y `WHATSAPP_OTP_TEMPLATE_LANGUAGE`. El nombre e idioma deben coincidir exactamente con la plantilla aprobada. Ejemplo: `verification_code` y `es`.
4. Reinicia el proceso web para que cargue los ajustes. Prueba `/reservar/` con un número permitido por tu cuenta/número de prueba de Meta. Por defecto, `WHATSAPP_OTP_SIMULATE` sigue el valor de `DJANGO_DEBUG`; para una prueba real deliberada en local, configura `WHATSAPP_OTP_SIMULATE=false`. En simulación el código se escribe en la consola del servidor y se devuelve a la interfaz de prueba; en envío real se llama a Graph API y el código no se devuelve al navegador. Una app Meta en desarrollo solo puede enviar a destinatarios de prueba autorizados.

No pegues tokens ni secretos en el chat, el código, capturas o el repositorio. La API puede aceptar el envío sin garantizar que el usuario lo haya recibido; consulta el estado de mensajes en WhatsApp Manager/webhooks si necesitas confirmar entrega. Los avisos operativos siguen usando su plantilla independiente `WHATSAPP_TEMPLATE_NAME`.

Para un botón nativo en los avisos automáticos, aprueba una plantilla operativa con cuatro parámetros de texto y un botón URL dinámico cuya base sea la URL pública del sitio seguida de `{{1}}`. Configura `PUBLIC_SITE_URL`, `WHATSAPP_DELIVERY_MODE=cloud`, las credenciales de Cloud API y `WHATSAPP_TEMPLATE_URL_BUTTON_INDEX` con el índice del botón aprobado (por ejemplo, `0`). El botón dirige al cliente a Mi cuenta y al estudio a la reserva administrativa. Sin el índice configurado se conserva la plantilla anterior sin botón; el mensaje incluye el enlace de texto cuando existe una URL pública válida. Los enlaces manuales y el microservicio no crean botones nativos.

La confirmación al aprobar Pago Móvil usa `WHATSAPP_CONFIRMATION_TEMPLATE_NAME` (por defecto `confirmacion_sesion`) y `WHATSAPP_CONFIRMATION_TEMPLATE_LANGUAGE` (por defecto el idioma general). Su cuerpo recibe exactamente tres parámetros: nombre, fecha `dd/mm/aaaa` y hora de 12 horas. Usa `WHATSAPP_DELIVERY_MODE=cloud_confirmations` para automatizar solo esa confirmación; los demás eventos conservan el enlace manual o microservicio. El modo `cloud` sigue automatizando todos los eventos con la plantilla general de cuatro parámetros. La plantilla de confirmación debe estar aprobada en Meta; no se le añaden componentes de botón dinámico de la plantilla general. `WHATSAPP_TOKEN` y `WHATSAPP_PHONE_ID` se aceptan como alias, dando prioridad a `WHATSAPP_ACCESS_TOKEN` y `WHATSAPP_PHONE_NUMBER_ID`. El envío usa la cola existente, respeta el consentimiento y no debe duplicarse con una llamada adicional desde la vista.

## Instagram API

La portada usa **Instagram API with Unified Login** para conectar una cuenta profesional iniciando sesión con Instagram o Facebook. El servidor obtiene el token del negocio y consulta las cuentas compartidas y su edge `/media` en `graph.facebook.com`; guarda ID, caption, tipo, timestamp, permalink y URL de imagen en `InstagramMedia` con upsert. La sincronización pagina hasta 10.000 publicaciones recientes (límite de la API); la portada muestra las visibles y el panel permite recorrerlas por páginas de 24. Las imágenes se sirven desde el CDN de Meta; puedes asignarlas a categorías u ocultarlas desde **Gestión > Portafolio**.

Documentación oficial: [Unified Login](https://developers.facebook.com/documentation/instagram-platform/instagram-api-with-unified-login), [inicio y configuración](https://developers.facebook.com/documentation/instagram-platform/instagram-api-with-unified-login/get-started), [autenticación](https://developers.facebook.com/documentation/instagram-platform/instagram-api-with-unified-login/authentication) y [crear la app de Instagram](https://developers.facebook.com/documentation/instagram-platform/create-an-instagram-app).

### Configuración en Meta

1. En Meta Developers usa una app tipo **Business** vinculada a un portafolio empresarial y abre **Instagram > API setup with Unified Login**. Esa es la opción recomendada que permite iniciar con Instagram o Facebook. No uses la opción heredada **Configuración de la API con inicio de sesión con Facebook**.
2. En **Configure your app**, crea una configuración que pida una cuenta de Instagram y el permiso básico. Registra el callback HTTPS `https://TU-DOMINIO/instagram/callback/` y copia el **Configuration ID**.
3. En **Generar identificadores de acceso**, agrega `@tu_cuenta` como **Evaluador de Instagram**. Acepta la invitación en Instagram: **Configuración > Permisos del sitio web > Aplicaciones y sitios web > Invitaciones de prueba**. La cuenta debe ser profesional y pública para esta prueba.
4. Guarda en `.env` el **Meta App ID** en `INSTAGRAM_APP_ID`, el **Meta App Secret** en `INSTAGRAM_APP_SECRET`, el Configuration ID en `INSTAGRAM_CONFIG_ID` y la URL exacta en `INSTAGRAM_REDIRECT_URI`. El login URL usa `prompt=login` para que el cliente pueda elegir Instagram en vez de continuar automáticamente con Facebook.
5. Genera una clave Fernet para cifrar los tokens:

```powershell
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

Guárdala en `INSTAGRAM_TOKEN_ENCRYPTION_KEY`. No pongas App Secret ni tokens en plantillas, JavaScript o capturas. Aunque el login de negocio use Facebook como host de redirección, la pantalla permite elegir Instagram; el perfil de Instagram no necesita un perfil personal de Facebook.

### Recordatorios de reservas

Para procesar la cola sin depender de Instagram o del tráfico web, configura en GitHub Actions el secreto `CRON_SECRET_TOKEN` con el mismo valor que en Render y la variable `BOOKING_SITE_URL` con el origen HTTPS de producción, sin ruta. Ejecuta `Booking reminders` manualmente para verificarlo. El flujo se programa cada 5 minutos, pero GitHub puede retrasar o incluso omitir ejecuciones; para avisos puntuales utiliza un worker o planificador supervisado. Son unas 8.640 ejecuciones al mes y pueden agotar la cuota de Actions en repositorios privados. No guardes el token en el repositorio.

### Tasa BCV para Pago Móvil

`Update BCV exchange rate` consulta BCV a las 08:30, 12:30 y 17:00 VET (12:30, 16:30 y 21:00 UTC) mediante `/api/tasks/sync-bcv/`. Usa `BOOKING_SITE_URL` y `CRON_SECRET_TOKEN`. Tambien puede ejecutarse `python manage.py sync_bcv_rate` o el boton **Sincronizar ahora** en Django Admin > Catalog > BCV rates. Por politica del estudio se aplica siempre la ultima tasa publicada, incluso si su fecha de valor es futura: por ejemplo, la del lunes 28 se usa desde que BCV la publica. `BCVRate.date` identifica el dia de registro y `value_date` la fecha publicada por BCV.

El scraper valida USD y fecha con BeautifulSoup, prioriza `#dolar strong` y conserva HTTPS verificado. Ante un error de cadena de certificados, `BCV_USE_SYSTEM_CA=true` reintenta con truststore y el almacen del sistema; tambien admite una CA valida mediante `BCV_CA_BUNDLE`. Nunca usa `verify=False`. Si BCV falla consulta `ve.dolarapi.com/v1/dolares/oficial`, identificada como fuente alternativa. Si ambas fuentes fallan conserva el ultimo registro y genera una alerta. No se inventa una tasa oficial de 58,45. `BCV_AUTO_SYNC=true` consulta automaticamente si falta un registro del dia. La cache dura 12 horas y comprueba cambios de version en BD para no conservar tasas antiguas entre procesos. El ajuste manual del dia no se sobreescribe. El wizard muestra fecha y fuente reales de la ultima tasa publicada, sin excluir fechas futuras. Un fallback anterior no sustituye una tasa publicada mas reciente. Sin registros se puede configurar `PAGO_MOVIL_VES_PER_USD` de forma explicita y revisada. GitHub Actions puede retrasar ejecuciones.

### Abono 30% y WhatsApp sin API de pago

El resumen `GET /api/v1/bookings/summary?serviceId=portrait&selectedHours=1` calcula precios desde el catalogo con `calculate_booking_payment`, Decimal y redondeo financiero. El abono es 30% y el saldo USD se obtiene por diferencia; sus equivalentes VES son informativos hasta el pago. La interfaz usa agenda horizontal y resumen en dos columnas, sin COP. `GET /api/v1/calendar` y `/api/v1/slots` aceptan `schedule=booking` para las siete franjas del diseño. Los codigos anteriores de pago, confirmacion y cancelacion se migran a `PENDING_DEPOSIT`, `CONFIRMED` y `CANCELLED`; se conservan estados operativos de sesion, edicion y entrega. `COMPLETED` exige saldo 70% verificado y sesion finalizada, tambien desde la actualizacion generica del administrador.

Antes del pago, `POST /api/v1/bookings/hold` recibe fecha, hora y cotizacion y reserva durante 15 minutos mediante bloqueos por dia y `select_for_update(nowait=True)`. El token pertenece a la sesion; otras sesiones no pueden tomar horarios solapados. Devuelve precio, tasa y desglose retenidos, que se mantienen en el modal aunque el catalogo o BCV cambien. El formulario envia `holdToken`, `paymentMethod`, referencia, banco, monto VES exacto e imagen a `/api/v1/payments/submit`; el servidor vuelve a verificar el token, la propiedad, los importes y la referencia unica. Las citas existentes usan `/api/v1/payments/deposit` con sesion del propietario y CSRF. El flujo nuevo verifica correo sin exigir un OTP de Meta para abrir WhatsApp. El enlace prepara el mensaje; el cliente adjunta la imagen y pulsa Enviar. Los campos COP retirados se archivan en auditoria antes de eliminarlos, sin convertirlos falsamente a VES. El efectivo nuevo se registra solo en USD.

El administrador recibe enlaces de confirmacion y recordatorio. `POST /api/v1/admin/bookings/<uuid>/balance` registra el saldo una sola vez tras finalizar la sesion, exclusivamente en USD; recibe `paymentMethod=cash` o `transferencia`, `reference` obligatoria para transferencia y `sessionCompleted=true`. Requiere sesion administrativa y CSRF. La tasa se muestra con hasta cuatro decimales para reproducir el calculo financiero. La plantilla de galeria acepta enlace privado y PIN, sin publicarlos ni eliminar sus controles de acceso.

Por defecto `WHATSAPP_DELIVERY_MODE=link` no usa Meta ni cobra por API. Los enlaces no se marcan como mensajes enviados: quedan como pendientes de accion manual en la cola. Para envio automatico opcional:

```bash
docker compose --profile whatsapp up -d --build whatsapp-free
docker compose logs -f whatsapp-free
```

Configura en `.env` un `WHATSAPP_FREE_SERVICE_TOKEN` aleatorio de al menos 32 caracteres y escanea el QR local con la cuenta del estudio. Para Django local usa `WHATSAPP_FREE_SERVICE_URL=http://127.0.0.1:3000`; para Django/worker en Docker usa `http://whatsapp-free:3000`. El endpoint es `POST /send-message`, con Bearer token y JSON `{phone, text, idempotencyKey}`. La sesion y claves enviadas persisten en el volumen `whatsapp_session`; el puerto solo se publica en loopback. El helper Python devuelve un enlace si el servicio no esta listo, sin fingir envio.

`whatsapp-web.js` es no oficial, requiere navegador y una maquina encendida; WhatsApp puede desconectarlo o restringir la cuenta. No hay garantia de entrega, disponibilidad o envio exactamente una vez ante una caida durante el envio. El QR y el volumen de sesion son credenciales: no compartirlos ni exponer el servicio a Internet. Una API sin cargos no implica alojamiento gratuito garantizado; los limites de GitHub Actions y APIs publicas tambien aplican. El OTP de autenticacion existente sigue separado y usa Meta en produccion; no se sustituye por enlaces porque estos no verifican identidad.

El workflow `Django tests` ejecuta verificaciones y pruebas con PostgreSQL en cada push y pull request. Por sí solo no bloquea el despliegue automático de Render: para usarlo como requisito antes de publicar, configura protección de rama que exija esta comprobación y despliega únicamente desde la rama protegida.

Para supervisión externa, `/api/v1/health` comprueba que la aplicación responde y `/api/v1/readiness` consulta la base de datos y devuelve HTTP 503 si no está disponible. Configura un proveedor de monitoreo para alertar por caídas; estas rutas no comprueban correo, WhatsApp, R2 ni que los mensajes se hayan entregado.

Los avisos de citas confirmadas usan los canales autorizados por el cliente. Configura SMTP, la plantilla aprobada de WhatsApp y `BOOKING_ALERT_EMAIL` y `BOOKING_ALERT_WHATSAPP` para el estudio.

### Conectar y sincronizar

Inicia sesión como administrador, abre **Gestión > Portafolio** y pulsa **Conectar Instagram**. En la ventana de Meta selecciona la opción para iniciar con Instagram, elige el portafolio y la cuenta profesional, y concede el permiso. Meta vuelve al callback HTTPS; el backend valida `state`, canjea el código, descubre el ID de la cuenta y cifra el token del negocio. La sincronización puede ejecutarse desde el botón **Sincronizar Instagram ahora**, con `python manage.py sync_instagram_media`, o mediante un cron externo gratuito que solicite `GET` o `POST /api/tasks/sync-instagram/`. Define `CRON_SECRET_TOKEN` como secreto aleatorio en el entorno (Render lo genera en el Blueprint) y llama al endpoint con `Authorization: Bearer <token>` o `?token=<token>`; las solicitudes sin token válido reciben `403`. El endpoint devuelve JSON con el número de publicaciones sincronizadas.

Para pruebas/aprovisionamiento manual se puede definir `INSTAGRAM_SYSTEM_USER_ACCESS_TOKEN` y, si el token abarca varias cuentas, `INSTAGRAM_ACCOUNT_ID`. Ambos valores son secretos y no se deben subir al repositorio. El vencimiento depende de la configuración elegida en Meta; si el token vence o se revoca, vuelve a conectar la cuenta desde el panel.

La sincronización completa inicial importa hasta 10.000 publicaciones y pagina automáticamente. Después, `python manage.py sync_instagram_media --loop` consulta Instagram cada 15 minutos por defecto (`INSTAGRAM_SYNC_INTERVAL_SECONDS`) y agrega los posts nuevos sin duplicarlos. Docker Compose ejecuta este worker como servicio `instagram-worker`; fuera de Docker, mantén el comando anterior con `--loop` en una terminal/proceso persistente. No se requieren webhooks para enterarse de nuevos posts; son para eventos como comentarios y mensajes.

## PostgreSQL con Docker

Con Docker Compose instalado, copia `.env.example` a `.env`, cambia `DJANGO_SECRET_KEY` y `POSTGRES_PASSWORD`, y arranca:

```powershell
docker compose up --build
```

La web queda en `http://127.0.0.1:4174`; PostgreSQL se publica en `POSTGRES_PUBLISHED_PORT` (por defecto `5433`) para evitar conflictos con una instalación local en `5432`. Dentro de Compose, Django conecta al servicio `db` en el puerto `5432`.

## Seguridad, retención y respaldo

Con `DJANGO_DEBUG=false`, el servicio se niega a arrancar con la clave Django de ejemplo o una clave menor a 44 caracteres. Este mínimo acepta el valor aleatorio Base64 de 256 bits que Render genera con `generateValue: true`. Mantén `DJANGO_ALLOWED_HOSTS` limitado a los dominios servidos por el sitio y usa HTTPS en el proxy; activa `DJANGO_SECURE_HSTS_SECONDS` solo después de comprobar HTTPS en todo el dominio. No expongas PostgreSQL ni el bucket privado a Internet.

La política operativa predeterminada conserva archivos de galería hasta 90 días después de su vencimiento y verificaciones OTP hasta 7 días después de expirar. La limpieza primero simula y no borra nada:

```powershell
python manage.py purge_private_data
python manage.py purge_private_data --apply
```

Ejecuta la simulación, revisa el alcance y conserva el resultado antes de confirmar. El comando invalida el PIN y borra originales/miniaturas, pero mantiene la ficha vencida y su evento de auditoría. Los comprobantes financieros, clientes y reservas no se eliminan automáticamente: define su retención con asesoría legal antes de añadir una purga para esos datos.

Antes de una actualización, respalda la base y los archivos juntos. Con Compose puedes crear archivos dentro de los contenedores y copiarlos a una carpeta de backups:

```powershell
New-Item -ItemType Directory -Force .\backups
docker compose exec -T db sh -c 'pg_dump -Fc -U "$POSTGRES_USER" "$POSTGRES_DB" -f /tmp/eusnolia.dump'
docker compose cp db:/tmp/eusnolia.dump .\backups\eusnolia.dump
docker compose exec -T web tar -czf /tmp/media.tar.gz -C /app/media .
docker compose cp web:/tmp/media.tar.gz .\backups\media.tar.gz
```

Restaura primero sobre una instancia aislada y valida usuarios, citas, comprobantes y galerías antes de cambiar tráfico:

```powershell
docker compose cp .\backups\eusnolia.dump db:/tmp/eusnolia.dump
docker compose exec -T db sh -c 'pg_restore --clean --if-exists -U "$POSTGRES_USER" -d "$POSTGRES_DB" /tmp/eusnolia.dump'
docker compose cp .\backups\media.tar.gz web:/tmp/media.tar.gz
docker compose exec -T web tar -xzf /tmp/media.tar.gz -C /app/media
```

Guarda backups cifrados fuera del servidor, limita quién puede descargarlos y prueba la restauración periódicamente. Si usas S3/R2, configura versionado/copia del bucket por separado.

## Importar SQLite anterior

El archivo de origen se conserva en `data/eusnolia.db`. Después de aplicar las migraciones a PostgreSQL, importa clientes, servicios, reservas, pagos, galerías, bloqueos y equipo:

```powershell
python manage.py import_legacy_sqlite --sqlite-path data/eusnolia.db
```

La importación es transaccional e idempotente. Los PIN de galerías se guardan con hash en PostgreSQL.

## Pruebas

```powershell
python manage.py test apps.core.tests --settings=config.settings_test
python manage.py check
python manage.py makemigrations --check --dry-run
```

La configuración de pruebas hereda PostgreSQL desde `config.settings`; Django crea una base temporal `test_<nombre>` y la elimina al terminar. El usuario configurado debe tener permisos para crear y eliminar esa base. No se usa SQLite para las pruebas.

## Aceptación antes de producción

Antes de desplegar, configura `DJANGO_DEBUG=false`, una `DJANGO_SECRET_KEY` aleatoria de al menos 50 caracteres, `DJANGO_ALLOWED_HOSTS` exacto y HTTPS en el proxy. Ejecuta `python manage.py check --deploy` con esas variables y resuelve las advertencias de seguridad; activa HSTS solo después de comprobar HTTPS de extremo a extremo.

Prueba en un entorno aislado una reserva OTP completa, las cuotas de reintento, agendamiento asistido y conflicto de horarios, aprobación/rechazo de Pago Móvil, cancelación y reconciliación de avisos, privacidad entre dos cuentas, descarga de originales, PIN vencido y purga en seco. Prueba SMTP con una cuenta sandbox y WhatsApp con número de prueba y plantilla aprobada; `sent` solo significa que el proveedor aceptó la solicitud. Comprueba el worker, backup y restauración en una base y volumen aislados, y valida configuración con `docker compose config` antes de actualizar tráfico.

El despliegue solo se hace después de verificar el remoto, rama, workflow, variables y destino de producción. No incluyas archivos `.env`, dumps, medios privados ni cambios locales ajenos en una publicación.

## Portafolio y presupuesto

En **Gestión > Portafolio**, el equipo puede crear y ordenar categorías, asignar cada publicación sincronizada de Instagram a una categoría, ocultar publicaciones y seleccionar el hero. Si aún no se configuró uno, la portada usa la publicación visible más reciente. También se puede subir una imagen propia de hasta 10 MB. Ejecuta `python manage.py migrate` para crear las categorías iniciales Retrato, Bodas y Moda.

En **Gestión > Presupuesto** se editan los precios base, horas incluidas, horas extra y adicionales. Los cambios se reflejan en el cotizador y aplican a nuevas reservas; no alteran importes históricos de citas ya creadas.

## Apps

- `accounts`: clientes, perfiles de personal y autenticación por sesión.
- `catalog`: servicios, adicionales y cálculo de precios.
- `bookings`: reservas, disponibilidad, bloqueos temporales y pagos.
- `galleries`: galerías y acceso con PIN.
- `dashboard`: métricas y operaciones administrativas.
- `core`: plantilla, health check y utilidades HTTP.

## API

- `GET /api/v1/health`
- `GET /api/v1/catalog`
- `POST /api/v1/quote`
- `GET /api/v1/slots?date=YYYY-MM-DD&hours=2`
- `GET /api/v1/calendar?month=YYYY-MM&hours=2`
- `POST /api/v1/payments/submit` crea la reserva y el pago pendiente de revisión en una sola operación, al recibir el comprobante.
- `POST /api/v1/admin/login` recibe usuario y contraseña y crea una sesión Django.
- `POST /api/v1/admin/logout` cierra la sesión administrativa.
- `POST /api/v1/admin/passkeys/register/options` y `/register/verify` registran una passkey desde Ajustes, solo con sesión admin y CSRF.
- `POST /api/v1/admin/passkeys/authenticate/options` y `/authenticate/verify` inician sesión con una passkey registrada; los retos vencen en 5 minutos y se consumen una sola vez.
- `GET /api/v1/admin/passkeys` y `DELETE /api/v1/admin/passkeys/<id>` listan y revocan passkeys de la cuenta autenticada.
- `POST /api/v1/admin/appointments/create` permite agendar un cliente desde el panel, valida disponibilidad y registra quién creó la cita.
- `POST /api/v1/admin/appointments/<uuid>/gallery` publica imágenes permanentes para una cita con `multipart/form-data` (`images`, `albumTitle`, `recipientEmail` y `recipientPhone`), protegido por sesión admin y CSRF. Si se corrige el contacto, el correo actualizado se usa para iniciar sesión en la cuenta vinculada a la reserva.
- `POST /api/v1/admin/galleries/manual` crea un álbum permanente sin cita usando `multipart/form-data` (`recipientName`, `recipientEmail`, `recipientPhone`, `albumTitle` e `images`); el cliente accede mediante su cuenta de ese correo.
- `GET /api/v1/admin/galleries` lista los álbumes del panel; `POST /api/v1/admin/galleries/<uuid>/images` agrega fotos; `POST /api/v1/admin/galleries/<uuid>/images/<uuid>/replace` reemplaza una; `DELETE /api/v1/admin/galleries/<uuid>/images/<uuid>` la elimina. Todas las mutaciones requieren sesión admin y CSRF.
- `POST /api/v1/client/login/send` y `POST /api/v1/client/login/verify` autentican a clientes con OTP de un solo uso.
- `POST /api/v1/client/google-login` verifica la credencial Google de One Tap y crea/enlaza una sesión de cliente.
- `POST /api/v1/client/phone` guarda el teléfono requerido después de entrar con Google y los consentimientos de notificación; requiere sesión y CSRF.
- `POST /api/v1/client/google-login` verifica la credencial Google de One Tap y crea/enlaza una sesión de cliente.
- `POST /api/v1/client/phone` guarda el teléfono requerido después de entrar con Google y el consentimiento WhatsApp; requiere sesión y CSRF.
- `GET /api/v1/client/session` y `POST /api/v1/client/logout` consultan y cierran la sesión del cliente.
- `GET /api/v1/client/dashboard` devuelve las citas, pagos y galerías de la cuenta autenticada.
- `PATCH /api/v1/client/notifications` actualiza el consentimiento de correo y WhatsApp de la sesión autenticada; requiere CSRF.
- `/api/v1/admin/*` requiere una sesión de personal con rol administrador; las solicitudes que modifican datos requieren CSRF.

El boton `wa.me` prepara conversaciones manuales; las notificaciones automaticas pueden usar el microservicio opcional y solo usan WhatsApp Business si se elige `WHATSAPP_DELIVERY_MODE=cloud`. Los pagos se reportan con referencia, monto en VES y captura; la reserva solo se confirma cuando la fotografa aprueba el comprobante desde el panel. Las imagenes solo se sirven mediante rutas autenticadas de propietario, personal autorizado o PIN temporal de galeria.
