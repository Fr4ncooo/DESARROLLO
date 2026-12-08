# Flujo CI/CD del módulo RR.HH. (Sprint 3)

Cómo se construye y opera el flujo: **Pull Request → Security Gate (DAST con OWASP ZAP) → Merge → despliegue automático en Google Cloud Run**.

```
 rama feature/ERP-xx ──► Pull Request a main
                              │
                              ▼
            GitHub Actions: ci.yml (se ejecuta en cada PR)
              ├─ Pruebas automáticas (SQLite temporal)
              └─ Security Gate: levanta la app y la escanea con ZAP
                              │  si falla ──► el merge queda BLOQUEADO
                              ▼
              aprobación de un compañero + merge en main
                              │
                              ▼
            GitHub Actions: deploy.yml (solo al fusionar en main)
              ├─ se autentica en Google Cloud SIN llaves (OIDC)
              ├─ construye la imagen y la sube a Artifact Registry
              └─ despliega en Cloud Run (secretos desde Secret Manager,
                 base de datos PostgreSQL en Cloud SQL)
                              │
                              ▼
                     URL pública con el cambio en vivo
```

## 1. Decisiones de seguridad

| Componente | Decisión |
|---|---|
| Nube | Google Cloud: Cloud Run (HTTPS administrado), Cloud SQL PostgreSQL, Secret Manager, Artifact Registry |
| Secretos | Solo en Secret Manager y variables de entorno; nunca en el código, el workflow ni la imagen |
| Acceso del pipeline | Workload Identity Federation (OIDC): no existe ninguna llave JSON; el acceso se limita a este repositorio |
| Permisos | Cuenta de servicio de despliegue y cuenta de servicio de ejecución separadas, con roles mínimos |
| Base de datos | PostgreSQL con SSL obligatorio, usuario propio de la aplicación, contraseña en Secret Manager, respaldos y protección contra borrado |
| Pruebas / CI | SQLite temporal en el runner: la CI no tiene credenciales de la base de producción |
| Producción | DEBUG desactivado, HTTPS forzado, cookies Secure, HSTS, errores genéricos |

## 2. Preparar Google Cloud (se ejecuta una sola vez, en Cloud Shell)

```bash
export PROJECT_ID=<id-del-proyecto>          # ej.: erp-rrhh-123456
export REGION=southamerica-west1             # Santiago de Chile
export REPO=Fr4ncooo/DESARROLLO
gcloud config set project $PROJECT_ID
```

1. **Crear el proyecto y vincular la facturación** desde la consola (console.cloud.google.com).
2. **Habilitar las APIs:**
   ```bash
   gcloud services enable run.googleapis.com sqladmin.googleapis.com secretmanager.googleapis.com \
     artifactregistry.googleapis.com iamcredentials.googleapis.com sts.googleapis.com
   ```
3. **Repositorio de imágenes:**
   ```bash
   gcloud artifacts repositories create erp --repository-format=docker --location=$REGION
   ```
4. **Base de datos PostgreSQL:**
   ```bash
   gcloud sql instances create erp-db --database-version=POSTGRES_16 --edition=ENTERPRISE \
     --tier=db-f1-micro --region=$REGION --storage-size=10GB \
     --backup-start-time=03:00 --ssl-mode=ENCRYPTED_ONLY --deletion-protection
   gcloud sql databases create erp --instance=erp-db
   DB_PASS=$(openssl rand -base64 24 | tr -d '/+=')
   gcloud sql users create erp_app --instance=erp-db --password="$DB_PASS"
   printf %s "$DB_PASS" | gcloud secrets create db-password --data-file=-
   unset DB_PASS
   ```
   Si la región no ofrece Cloud SQL, usa otra (por ejemplo `southamerica-east1`) y cambia `REGION` también en `deploy.yml`.
5. **Secretos de la aplicación** (los valores nunca se muestran ni se guardan en archivos):
   ```bash
   python3 -c "import secrets;print(secrets.token_urlsafe(60),end='')" | gcloud secrets create django-secret-key --data-file=-
   python3 -c "import base64,os;print(base64.urlsafe_b64encode(os.urandom(32)).decode(),end='')" | gcloud secrets create data-encryption-key --data-file=-
   read -rs -p "Clave del usuario admin (mín. 10 caracteres): " P; printf %s "$P" | gcloud secrets create demo-admin-password --data-file=-; unset P
   read -rs -p "Clave del usuario rrhh (mín. 10 caracteres): " P; printf %s "$P" | gcloud secrets create demo-rrhh-password --data-file=-; unset P
   ```
6. **Cuentas de servicio con permisos mínimos:**
   ```bash
   gcloud iam service-accounts create erp-runtime --display-name="ERP ejecucion"
   gcloud iam service-accounts create erp-deployer --display-name="ERP despliegue (GitHub Actions)"
   RUNTIME=erp-runtime@$PROJECT_ID.iam.gserviceaccount.com
   DEPLOYER=erp-deployer@$PROJECT_ID.iam.gserviceaccount.com

   # La aplicación solo puede conectarse a Cloud SQL y leer sus propios secretos
   gcloud projects add-iam-policy-binding $PROJECT_ID --member=serviceAccount:$RUNTIME --role=roles/cloudsql.client
   for S in django-secret-key data-encryption-key db-password demo-admin-password demo-rrhh-password; do
     gcloud secrets add-iam-policy-binding $S --member=serviceAccount:$RUNTIME --role=roles/secretmanager.secretAccessor
   done

   # El pipeline solo puede desplegar en Cloud Run y subir imágenes
   gcloud projects add-iam-policy-binding $PROJECT_ID --member=serviceAccount:$DEPLOYER --role=roles/run.admin
   gcloud projects add-iam-policy-binding $PROJECT_ID --member=serviceAccount:$DEPLOYER --role=roles/artifactregistry.writer
   gcloud iam service-accounts add-iam-policy-binding $RUNTIME --member=serviceAccount:$DEPLOYER --role=roles/iam.serviceAccountUser
   ```
7. **Autenticación sin llaves desde GitHub (Workload Identity Federation):**
   ```bash
   PROJECT_NUMBER=$(gcloud projects describe $PROJECT_ID --format='value(projectNumber)')
   gcloud iam workload-identity-pools create github --location=global --display-name="GitHub Actions"
   gcloud iam workload-identity-pools providers create-oidc github-provider --location=global \
     --workload-identity-pool=github --issuer-uri="https://token.actions.githubusercontent.com" \
     --attribute-mapping="google.subject=assertion.sub,attribute.repository=assertion.repository" \
     --attribute-condition="assertion.repository=='$REPO'"
   gcloud iam service-accounts add-iam-policy-binding $DEPLOYER --role=roles/iam.workloadIdentityUser \
     --member="principalSet://iam.googleapis.com/projects/$PROJECT_NUMBER/locations/global/workloadIdentityPools/github/attribute.repository/$REPO"
   echo "projects/$PROJECT_NUMBER/locations/global/workloadIdentityPools/github/providers/github-provider"
   ```
   El último comando imprime el valor para el secreto `GCP_WIF_PROVIDER`.

## 3. Configurar GitHub

1. **Secrets del repositorio** (Settings > Secrets and variables > Actions > New repository secret):
   - `GCP_PROJECT_ID`: el ID del proyecto.
   - `GCP_WIF_PROVIDER`: el texto impreso en el paso 7.
   - `GCP_DEPLOY_SA`: `erp-deployer@<ID_PROYECTO>.iam.gserviceaccount.com`.
   Ninguno es una llave ni una contraseña, pero se guardan como secretos igualmente.
2. **Entorno** `produccion` (Settings > Environments > New environment).
3. **Colaboradores:** agregar al docente en Settings > Collaborators.
4. **Primer Pull Request:** abre un PR con estos archivos para que los checks `Pruebas automáticas` y `Security Gate - DAST (OWASP ZAP)` se ejecuten una vez; solo después aparecen en la lista de checks obligatorios.
5. **Proteger la rama main** (Settings > Branches > regla de `main`, o Rulesets):
   - Require a pull request before merging, con 1 aprobación.
   - Require status checks to pass before merging: `Pruebas automáticas` y `Security Gate - DAST (OWASP ZAP)`.
   - Require branches to be up to date before merging.
   - Do not allow bypassing the above settings (incluye administradores).
   Con esto GitHub bloquea el merge si el escaneo falla, y el despliegue solo ocurre después de un merge.

## 4. Primer despliegue

1. Fusiona el PR inicial: `deploy.yml` se ejecuta solo.
2. Obtén la URL pública:
   ```bash
   gcloud run services describe erp-rrhh --region $REGION --format='value(status.url)'
   ```
3. Entra a la URL con el usuario `admin` y la clave que guardaste en Secret Manager. Si algo falla, revisa los registros en Cloud Run > erp-rrhh > Registros.
4. Si el despliegue falla por permisos de Secret Manager, otorga `roles/secretmanager.viewer` a la cuenta `erp-deployer`.

## 5. Probar la API

```bash
URL=https://<tu-servicio>.run.app
curl -s $URL/health/
curl -s $URL/api/v1/
read -rs -p "Clave: " CLAVE
TOKEN=$(curl -s -X POST $URL/api/v1/auth/token/ -H "Content-Type: application/json" \
  -d "{\"username\":\"admin\",\"password\":\"$CLAVE\"}" | python3 -c "import sys,json;print(json.load(sys.stdin)['access_token'])")
unset CLAVE
curl -s "$URL/api/v1/empleados/?limite=5" -H "Authorization: Bearer $TOKEN"
curl -si $URL/api/v1/empleados/ | head -5        # sin token: 401
```
En las capturas **no muestres el valor del token**.

## 6. Demostrar el flujo con un nuevo avance

1. En Jira, crear el sprint **Sprint 3 - Automatización CI/CD y Despliegue Cloud** y un ticket para el avance (ej.: ERP-50 "Endpoint de vacaciones").
2. Crear la rama con el código del ticket y hacer el cambio:
   ```bash
   git checkout -b feature/ERP-50-endpoint-vacaciones
   # ...editar el código...
   git add . && git commit -m "ERP-50 #comment agrega endpoint de vacaciones"
   git push -u origin feature/ERP-50-endpoint-vacaciones
   ```
3. Abrir el Pull Request hacia `main` y esperar los checks: si el Security Gate falla, el botón de merge queda bloqueado.
4. Un compañero aprueba y se hace el merge.
5. En la pestaña Actions aparece el despliegue; al terminar, el cambio se ve en la URL pública.
6. Cerrar el ticket con otro Smart Commit o desde el tablero: `ERP-50 #done`.

Para que Jira muestre las ramas y los PR hay que instalar la app **GitHub for Jira** y conectar el repositorio.

## 7. Evidencias para el informe
- Consola de Cloud Run (servicio, URL, variables y secretos referenciados, sin valores) y de Cloud SQL (instancia, SSL, respaldos).
- Secret Manager con los nombres de los secretos (sin abrir sus valores).
- Roles de las cuentas de servicio.
- Pestaña Actions con `ci.yml` y `deploy.yml` en verde; el reporte `reporte-zap` descargado desde los artefactos.
- Protección de main (Require status checks activo).
- Un PR con el check fallando y bloqueado, y otro aprobado y fusionado.
- Prueba de consumo de la API (sin token, con token y datos enmascarados).
- Tablero de Jira con el Sprint 3.

## 8. Costos y limpieza
Cloud SQL se cobra mientras exista, aunque no se use. Cuando termine la evaluación:
```bash
gcloud run services delete erp-rrhh --region $REGION
gcloud sql instances patch erp-db --no-deletion-protection
gcloud sql instances delete erp-db
```
Configura una alerta de presupuesto en Facturación > Presupuestos y alertas.
