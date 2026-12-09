# Flujo CI/CD del módulo RR.HH. (Sprint 3) — paso a paso

Flujo completo: **rama de trabajo → Pull Request → Pruebas + Security Gate (DAST con OWASP ZAP) → aprobación y Merge → despliegue automático en Render → cambio en vivo en la URL pública**.

```
 rama feature/ERP-xx ──► Pull Request hacia main
                              │
                              ▼
            GitHub Actions: ci.yml (en cada PR y en cada push al PR)
              ├─ Pruebas automáticas: migraciones al día, check --deploy de Django
              │   y 25 pruebas contra una PostgreSQL efímera del runner
              └─ Security Gate - DAST: levanta la app en el runner y la escanea con OWASP ZAP
                              │  si algo falla ──► GitHub BLOQUEA el Merge
                              ▼
              aprobación de un compañero + Merge en main
                              │
                              ▼
            GitHub Actions: deploy.yml (solo con el Merge en main)
              ├─ llama al Deploy Hook de Render con el commit exacto (?ref=SHA)
              ├─ espera hasta que /health/ responda con ese commit
              └─ prueba de humo: HSTS presente y la API rechaza peticiones sin token
                              │
                              ▼
            Render: construye la imagen Docker, aplica migraciones en PostgreSQL
            y publica en https://<servicio>.onrender.com (HTTPS administrado)
```

## 1. Decisiones de seguridad

| Componente | Decisión |
|---|---|
| Nube | Render: Web Service Docker (TLS administrado, certificado automático) + Render PostgreSQL. Infraestructura declarada en `render.yaml` (Blueprint) |
| Secretos | Variables de entorno de Render. `DJANGO_SECRET_KEY` la genera Render (`generateValue`); `DATA_ENCRYPTION_KEY` y claves demo se ingresan en el Dashboard (`sync: false`); `DATABASE_URL` la inyecta Render desde la BD. Nada en el código, el workflow, la imagen ni GitHub |
| Despliegue | Auto-deploy de Render **desactivado** (`autoDeployTrigger: off`). Solo `deploy.yml` despliega, y solo después de un Merge en main protegida |
| Acceso del pipeline | GitHub solo tiene el **Deploy Hook** (permiso mínimo: iniciar un deploy de este servicio). No hay API key de la cuenta de Render en GitHub. Guardado como secreto del entorno `produccion` |
| Base de datos | PostgreSQL administrada, `ipAllowList: []` (sin acceso desde Internet, solo red privada de Render), usuario propio `erp_app`, contraseña generada por Render, ORM de Django (consultas parametrizadas), datos sensibles cifrados con Fernet |
| Pruebas / CI | PostgreSQL efímera dentro del runner (sin contraseña, sin puertos públicos, se destruye al terminar) y SQLite en el DAST. La CI nunca conoce la URL ni las credenciales de la BD de producción |
| Producción | `DEBUG=False`, `ALLOWED_HOSTS` limitado al dominio exacto del servicio, HTTPS forzado, cookies `Secure`/`HttpOnly`, HSTS 1 año, CSP, errores genéricos 404/500, contenedor sin root |

## 2. Preparar Render (una sola vez)

1. Crear una cuenta en https://render.com (inicia sesión con GitHub) y **activar 2FA** en *Account Settings > Security*.
2. Autorizar a Render el acceso **solo al repositorio** del proyecto (GitHub > Settings > Applications > Render > *Only select repositories*).
3. Generar la llave de cifrado en tu equipo (no la guardes en ningún archivo del repositorio; guárdala en un gestor de contraseñas: sin ella los datos cifrados no se pueden leer):
   ```powershell
   python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
   ```
4. En Render: **New > Blueprint**, elegir el repositorio y la rama `main`. Render lee `render.yaml` y muestra lo que creará (`erp-db` y `erp-rrhh`).
5. Render pide los valores marcados `sync: false`:
   - `DATA_ENCRYPTION_KEY`: la llave del paso 3.
   - `DEMO_ADMIN_PASSWORD` y `DEMO_RRHH_PASSWORD`: contraseñas de al menos 10 caracteres para los usuarios `admin` y `rrhh`.
6. **Apply**. Render crea la base de datos y el servicio y hace el primer despliegue (tarda unos minutos). Al terminar, copia la URL pública del servicio (ej.: `https://erp-rrhh.onrender.com`).
7. Obtener el **Deploy Hook**: *erp-rrhh > Settings > Deploy Hook*. Cópialo sin pegarlo en ningún archivo ni chat. Si alguna vez se filtra, usa *Regenerate* y actualiza el secreto en GitHub.
8. Verificar el endurecimiento de la BD: *erp-db > Info > Access Control* debe indicar que no hay IPs permitidas (solo conexiones internas).

> Plan gratuito: el servicio "duerme" tras 15 min sin tráfico (la primera visita tarda ~1 min) y la BD gratuita caduca a los 30 días. Suficiente para la evaluación; para uso real se usa un plan pagado.

## 3. Configurar GitHub

1. **Entorno** `produccion`: *Settings > Environments > New environment*.
   - *Deployment branches and tags*: **Selected branches** → `main` (solo main puede desplegar).
   - *Environment secrets* → `RENDER_DEPLOY_HOOK_URL` = el Deploy Hook del paso 2.7.
   - *Environment variables* → `RENDER_URL` = la URL pública (ej.: `https://erp-rrhh.onrender.com`, sin `/` final). No es secreta.
2. **Colaboradores**: agregar al docente en *Settings > Collaborators*.
3. **Seguridad del repositorio** (*Settings > Code security*): activar *Secret scanning* y *Push protection* (bloquean un push que contenga una llave).
4. **Primer Pull Request**: subir estos cambios en una rama y abrir un PR hacia `main` para que los checks `Pruebas automáticas` y `Security Gate - DAST (OWASP ZAP)` se ejecuten una vez; solo después aparecen en la lista de checks obligatorios.
5. **Proteger la rama main** (*Settings > Branches > Add rule* para `main`, o *Rules > Rulesets*):
   - Require a pull request before merging, con **1 aprobación**.
   - Require status checks to pass before merging: `Pruebas automáticas` y `Security Gate - DAST (OWASP ZAP)`.
   - Require branches to be up to date before merging.
   - Do not allow bypassing the above settings (incluye administradores).
   - Block force pushes.

   Con esto GitHub bloquea el Merge si el escaneo o las pruebas fallan, y como `deploy.yml` solo corre con push a `main`, el despliegue ocurre únicamente tras un Merge aprobado.

## 4. Conectar Jira con GitHub

1. En Jira: *Apps > Explore more apps* → instalar **GitHub for Jira** y conectar la organización/cuenta y el repositorio.
2. Crear el sprint **Sprint 3 - Automatización CI/CD y Despliegue Cloud** con los tickets (ej.: migración a Render, pipeline CI, Security Gate, protección de main, endpoint nuevo).
3. Usar la clave del ticket en la rama, los commits y el título del PR (ej.: `ERP-50`). Así el ticket muestra ramas, commits, PR, checks y despliegues.

## 5. Probar la API en la nube

```bash
URL=https://erp-rrhh.onrender.com
curl -s $URL/health/                     # {"status":"ok","version":"<commit>"}
curl -s $URL/api/v1/                     # inventario de endpoints
curl -si $URL/api/v1/empleados/ | head -5  # sin token: 401
read -rs -p "Clave: " CLAVE
TOKEN=$(curl -s -X POST $URL/api/v1/auth/token/ -H "Content-Type: application/json" \
  -d "{\"username\":\"rrhh\",\"password\":\"$CLAVE\"}" | python3 -c "import sys,json;print(json.load(sys.stdin)['access_token'])")
unset CLAVE
curl -s "$URL/api/v1/empleados/?limite=5" -H "Authorization: Bearer $TOKEN"   # RUT enmascarado, sin sueldo
curl -s "$URL/api/v1/licencias/?folio=LM-12345" -H "Authorization: Bearer $TOKEN"
curl -s -X POST $URL/api/v1/auth/revocar/ -H "Authorization: Bearer $TOKEN" -o /dev/null -w "%{http_code}\n"  # 204
```
En Postman: `POST /api/v1/auth/token/` con body JSON, y luego *Authorization > Bearer Token*. **En las capturas no muestres el token ni las contraseñas.**

## 6. Demostrar el flujo con un nuevo avance (Etapa 4)

Sugerencia de avance: el modelo `Vacacion` ya existe pero no tiene endpoint en la API → **ERP-50 "Endpoint de estado de vacaciones"** (`GET /api/v1/vacaciones/?empleado=<id>`, con token, validación de parámetros y lista blanca de campos).

1. En Jira, mover ERP-50 a *En curso*.
2. Crear la rama y hacer el cambio (con su prueba en `inicio/tests.py`):
   ```bash
   git checkout main && git pull
   git checkout -b feature/ERP-50-endpoint-vacaciones
   # ...editar inicio/api.py, inicio/api_urls.py e inicio/tests.py...
   git add .
   git commit -m "ERP-50 #comment agrega endpoint de estado de vacaciones #time 2h"
   git push -u origin feature/ERP-50-endpoint-vacaciones
   ```
3. Abrir el PR `feature/ERP-50-endpoint-vacaciones → main` con título `ERP-50 Endpoint de estado de vacaciones`.
4. **Evidencia del bloqueo**: mientras los checks corren (o si fallan) el botón *Merge* aparece deshabilitado. Para mostrar un fallo real, puedes subir un commit que quite una cabecera de seguridad y ver cómo el DAST falla; luego revertirlo.
5. Con los checks en verde, un compañero aprueba y se hace el Merge.
6. En *Actions* se ejecuta **CD - Despliegue en Render**; el resumen del job muestra la URL y el commit en vivo.
7. Abrir `https://<servicio>.onrender.com/api/v1/` y ver el nuevo endpoint listado (y `/health/` con el nuevo commit).
8. Cerrar el ticket: commit con `ERP-50 #done` o desde el tablero.

## 7. Evidencias para el informe (sin mostrar valores secretos)

- Render: servicio `erp-rrhh` (URL, *Environment* con los nombres de las variables, valores ocultos), *Settings* con Auto-Deploy en **Off**, *Events* con los despliegues.
- Render: `erp-db` (*Info*: PostgreSQL 16, *Access Control* sin IPs permitidas).
- GitHub: regla de protección de `main`; entorno `produccion` con el secreto (solo el nombre); *Actions* con `ci.yml` y `deploy.yml` en verde; artefacto `reporte-zap` descargado.
- Un PR bloqueado por el check en rojo y otro aprobado y fusionado.
- Prueba de consumo de la API: sin token (401), con token (200, RUT enmascarado), parámetros inválidos (400).
- Tablero de Jira del Sprint 3 y el panel *Development* del ticket con rama, commits, PR y despliegue.

## 8. Rotación y limpieza

- Rotar el Deploy Hook: Render > Settings > Deploy Hook > *Regenerate* y actualizar `RENDER_DEPLOY_HOOK_URL`.
- Rotar `DJANGO_SECRET_KEY`: editar la variable en Render (cierra todas las sesiones).
- **No** cambiar `DATA_ENCRYPTION_KEY` sin re-cifrar los datos (`python manage.py cifrar_datos_existentes`).
- Al terminar la evaluación: borrar `erp-rrhh` y `erp-db` en Render (*Settings > Delete*).
