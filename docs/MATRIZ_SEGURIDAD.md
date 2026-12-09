# Matriz de Seguridad por Componente del Software — Módulo 2: Recursos Humanos

Base para las Etapas 1 y 2 del informe. Completar las columnas de evidencia con capturas propias (sin valores secretos).

## Arquitectura

```
 Navegador / Postman / futura App móvil
            │  HTTPS (TLS 1.2+, certificado administrado por Render, HSTS)
            ▼
 Proxy/balanceador de Render ── termina TLS, reenvía X-Forwarded-Proto
            │
            ▼
 Web Service "erp-rrhh" (contenedor Docker, usuario sin root, gunicorn + Django)
   - Web: login, fichas de personal, licencias, vacaciones
   - API REST /api/v1/ (token Bearer)
            │  red privada de Render (sin exposición pública)
            ▼
 Render PostgreSQL "erp-db" (ipAllowList vacía, usuario erp_app, datos sensibles cifrados con Fernet)

 GitHub Actions ──(Deploy Hook secreto, ?ref=SHA)──► Render   [solo tras Merge en main protegida]
```

## Matriz

| Componente / Criterio | Amenazas o riesgos identificados | Controles y solución técnica aplicada / evaluada | Evidencia o verificación en el proyecto |
|---|---|---|---|
| **1. Sistemas y conexiones de nube (3.1.1)** | Exposición de secretos de despliegue; acceso no autorizado a la consola de Render o al repositorio; despliegue de código no revisado; fuga de trazas internas (DEBUG); robo de sesión por HTTP sin cifrar; contenedor comprometido con privilegios de root | Secretos solo como variables de entorno de Render (`generateValue` / `sync: false`) y secreto del entorno `produccion` de GitHub; `render.yaml` sin valores sensibles. 2FA en Render y GitHub; Render autorizado solo a este repositorio. Auto-deploy desactivado (`autoDeployTrigger: off`): solo `deploy.yml` despliega tras Merge en `main` protegida; el Deploy Hook solo permite disparar un deploy (mínimo privilegio, rotable). `DEBUG=False`, plantillas 404/500 genéricas, `ALLOWED_HOSTS` = dominio exacto del servicio. HTTPS forzado (`SECURE_SSL_REDIRECT`, `SECURE_PROXY_SSL_HEADER`), HSTS 1 año, cookies `Secure`/`HttpOnly`/`SameSite`. Imagen Docker con usuario sin privilegios (uid 10001). Arranque falla si falta `DJANGO_SECRET_KEY` | `render.yaml`; Render > Environment (solo nombres); Settings > Auto-Deploy Off; GitHub > Environments > produccion; `python manage.py check --deploy` en la CI; respuesta de `/no-existe/` sin trazas; cabecera `Strict-Transport-Security` en la URL pública |
| **2. Servicios web / APIs (3.1.2)** — OWASP API Top 10 | API1/API5: acceso a fichas de otros o a funciones de admin. API2: robo o fuerza bruta de credenciales/tokens. API3: exposición de sueldos, diagnósticos o RUT. API4: abuso de recursos. API8: mala configuración (CORS abierto, errores con detalle). API9: endpoints sin inventario. Webhook de despliegue usado por terceros | Token Bearer aleatorio de 256 bits, válido 30 min, guardado solo como huella SHA-256, revocable (`/auth/revocar/`); bloqueo de 15 min tras 5 intentos fallidos. Autorización por rol: solo admin ve el RUT completo. Lista blanca de campos: nunca sueldo, AFP, salud ni diagnóstico. Validación estricta: `Content-Type` JSON (415), cuerpo ≤ 4 KB (413), `limite` 1–50, folio con expresión regular (400). 60 peticiones/min por token (429). Sin CORS, CSP, `nosniff`, `Cache-Control: no-store`, errores JSON genéricos. Versionado `/api/v1/` e inventario en la raíz. Deploy Hook guardado como secreto, enmascarado en registros, uso solo desde `main`, rotable | `inicio/api.py`; pruebas `ApiTests` (401, 400, 415, 429, enmascarado, revocación); consumo con curl/Postman contra `https://<servicio>.onrender.com/api/v1/` (ver docs/CICD.md §5) |
| **3. Aplicaciones móviles (3.1.3)** — OWASP Mobile Top 10 | Robo del token almacenado en el dispositivo; ataques Man-in-the-Middle en Wi-Fi públicas; credenciales escritas en el APK; capturas o registros con datos de empleados; dispositivo rooteado; app modificada | Ver evaluación detallada abajo: token en Keystore/Keychain, nunca la contraseña; TLS obligatorio + certificate pinning; sin secretos en el binario; datos sensibles no persistidos; ofuscación y detección de root/jailbreak | Justificación técnica en la sección siguiente; la API ya entrega lo necesario para un cliente móvil seguro (token corto y revocable, RUT enmascarado, sin datos médicos) |
| **4. Motores de base de datos (3.1.4)** | Credenciales expuestas; acceso directo desde Internet; privilegios excesivos; inyección SQL; robo de datos en reposo; pruebas de la CI que alteren o lean datos de producción | Render PostgreSQL 16 administrada con `ipAllowList: []` (solo red privada de Render). Usuario dedicado `erp_app` con contraseña generada por Render y entregada como `DATABASE_URL` (nunca en código). ORM de Django (consultas parametrizadas) y validación de entradas. Sueldo base y observación médica (diagnóstico) cifrados con Fernet (AES + HMAC) con llave fuera de la BD; contraseñas con PBKDF2-SHA256 y sal. Opción `DB_SSL_REQUIRE=True` si se usa la conexión externa. CI con PostgreSQL efímera dentro del runner y DAST con SQLite: la CI no tiene ninguna credencial de producción. Migraciones versionadas aplicadas al iniciar; la CI verifica que no falten migraciones | `render.yaml` (bloque `databases`); Render > erp-db > Access Control; `inicio/cifrado.py`; prueba `test_datos_sensibles_se_guardan_cifrados`; job `Pruebas automáticas` (servicio `postgres` efímero); datos persistentes tras un redeploy |

## Evaluación de seguridad para la futura App móvil corporativa (3.1.3)

Caso: app para el personal de RR.HH. que consulta fichas y estado de licencias usando `/api/v1/`.

| Control OWASP Mobile Top 10 (2024) | Aplicación al módulo RR.HH. | Justificación |
|---|---|---|
| **M1 Uso indebido de credenciales** | La app no incluye usuarios, contraseñas ni llaves en el código. Pide usuario y clave, obtiene el token y **descarta la contraseña** | Un APK/IPA se puede descompilar; cualquier secreto embebido sería público |
| **M3 Autenticación/autorización insegura** | Usa el token Bearer de 30 min; al expirar o recibir 401 pide login de nuevo; botón "Cerrar sesión" llama a `/auth/revocar/`. La autorización se decide **siempre en el servidor** (rol admin/rrhh), nunca ocultando botones en la app | El cliente móvil no es confiable; el servidor ya aplica rol, enmascarado y límites |
| **M5 Comunicación insegura** | Solo HTTPS (Android: `cleartextTrafficPermitted=false` en Network Security Config; iOS: ATS sin excepciones). **Certificate pinning** de la clave pública del dominio con un pin de respaldo. No aceptar certificados de usuario | Evita MITM en Wi-Fi públicas aunque el atacante instale un certificado falso |
| **M9 Almacenamiento inseguro de datos** | Token en **Android Keystore / EncryptedSharedPreferences** o **iOS Keychain** (`kSecAttrAccessibleWhenUnlockedThisDeviceOnly`). No guardar fichas ni licencias en disco/caché; borrar el token al cerrar sesión | Si roban el teléfono, el token no se puede extraer ni migrar a otro equipo y expira en 30 min |
| **M6 Controles de privacidad inadecuados** | Mostrar el RUT enmascarado que entrega la API; bloquear capturas en pantallas con datos (`FLAG_SECURE`); ocultar contenido en el selector de apps | Datos personales y laborales protegidos por la Ley 19.628 |
| **M8 Mala configuración de seguridad** | `android:debuggable=false`, `allowBackup=false`, sin registros (`Log`) con tokens o respuestas de la API | Evita extraer datos por ADB o respaldos |
| **M7 Protección binaria insuficiente** | Ofuscación (R8/ProGuard), detección de root/jailbreak y de manipulación (Play Integrity / App Attest) antes de permitir el login | Dificulta modificar la app para saltar controles locales |
| **M2 Cadena de suministro** y **M4 Validación de entradas** | Dependencias fijadas y analizadas; validar entradas antes de enviarlas (la API además valida y responde 400) | Defensa en profundidad |

Mejora recomendada para producción: autenticación de dos factores para el rol administrador y refresh token rotativo de un solo uso.

## Tabla de Trazabilidad del Pipeline CI/CD (Sprint 3)

| Ticket Jira (Sprint 3) | Rama y Pull Request | Análisis automatizado elegido | Resultado y evidencia del Security Gate | Mecanismo y resultado del despliegue cloud (CD) |
|---|---|---|---|---|
| ERP-__ Migración del despliegue a Render | `feature/ERP-__-render` → main (PR #__) | DAST — OWASP ZAP baseline (`ci.yml`) | Check aprobado (adjuntar captura y `reporte-zap`) | `deploy.yml` → Deploy Hook de Render; commit en vivo en `https://__.onrender.com/health/` |
| ERP-__ Endpoint de estado de vacaciones | `feature/ERP-__-endpoint-vacaciones` → main (PR #__) | DAST — OWASP ZAP baseline | Check aprobado (captura + reporte); PR previo bloqueado si falló | Despliegue automático exitoso; endpoint visible en `https://__.onrender.com/api/v1/` |
