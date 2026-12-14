# Diagnóstico de servidores desde AWX

**Playbook:** `playbooks/diagnostico_servidor.yml`. Recibe una sola IP en
`diagnostico_ip`, acepta IPv4 o IPv6 y la busca en el grupo
`diagnostico_servidores`. Si la IP no está registrada o coincide con varios
hosts, el job falla sin abrir ninguna conexión al destino.

Desde el entorno de ejecución, el playbook prueba solo el puerto TCP configurado.
Si está abierto, abre una sesión SSH (Linux) o WinRM (Windows), lee el hostname
real, identifica el sistema operativo y su versión, y lista los servicios en
ejecución que son visibles para la cuenta. No instala paquetes, no reinicia
servicios y no consulta procesos o puertos de aplicaciones. No usa ICMP: un
puerto abierto por sí solo no confirma que las credenciales funcionen.

## Configuración en AWX

1. **Project.** Usa el proyecto de este repositorio, o crea uno de tipo **Git**.
   Una vez publicados los cambios en la rama que utiliza AWX, sincroniza el
   proyecto. Selecciona `playbooks/diagnostico_servidor.yml`, no `site.yml`.
2. **Execution Environment (EE).** Usa una imagen con `ansible-core` 2.19 o
   2.20, cliente OpenSSH y `pywinrm` instalado en el Python del EE. Coloca
   `ansible.windows` en el EE; si lo construyes con Ansible Builder, puedes usar
   el `requirements.yml` del repositorio en `dependencies.galaxy` y declarar
   `pywinrm` en `dependencies.python`. La red y el DNS del EE deben alcanzar
   directamente los destinos. Este playbook no comprueba rutas por bastion
   SSH o proxy WinRM.
3. **Inventory.** Crea `Servidores - Diagnóstico`. Usa
   [`inventories/diagnostico/hosts.yml`](../inventories/diagnostico/hosts.yml)
   como ejemplo. Carga tus hosts y grupos manualmente, o crea una **Source**
   de tipo **Sourced from a Project** apuntando a tu archivo de inventario
   real y sincronízala. No uses las direcciones de documentación del ejemplo.
   Incluye los hosts en `diagnostico_servidores` (puedes hacerlo por subgrupos).
   Reserva el nombre `localhost` para el entorno de ejecución.
   - **Linux:** `ansible_connection: ssh`, `ansible_host` con su IP o FQDN y
     `ansible_port: 22` o el puerto real. El servidor necesita SSH y un Python
     compatible. Mantén la verificación SSH habilitada y distribuye las
     claves de host verificadas en el `known_hosts` que usa el EE.
   - **Windows:** `ansible_connection: winrm` y un listener configurado.
     El ejemplo usa HTTPS en `5986` con NTLM y validación del certificado;
     usa solo el método de autenticación autorizado en tu entorno. Conecta
     por el FQDN del certificado y coloca la CA de confianza en el EE
     (si es una CA privada, puedes indicar su PEM en `ansible_winrm_ca_trust_path`).
     La cuenta necesita acceso a WinRM y permiso para consultar los servicios.
   - Si `ansible_host` es un **FQDN**, añade `diagnostico_ip_inventario` con la
     IP que se ingresará en el Survey. La IP selecciona el host; la conexión
     sigue usando el endpoint del inventario para respetar su identidad SSH
     o TLS. Mantén esa asociación actualizada.
4. **Credentials.** Crea credenciales tipo **Machine** distintas: una para la
   cuenta/clave SSH de Linux y otra para la cuenta/contraseña de Windows.
   No pongas contraseñas ni claves privadas en el inventario o el Survey.
   No se requiere `sudo` para la consulta habitual. Evita incluir
   `ansible_user` en el inventario si quieres usar el usuario de la credencial.
5. **Templates → Add job template.** Crea `Diagnóstico de servidor por IP`
   con **Job Type: Run**, el inventario, proyecto, playbook y EE de los pasos
   anteriores. En **Credentials**, habilita **Prompt on Launch** para elegir
   la credencial Machine correspondiente al sistema. Si prefieres que no
   haya que elegirla, crea dos templates (`Diagnóstico Linux` y
   `Diagnóstico Windows`) con credenciales fijas e inventarios separados por
   plataforma, manteniendo `diagnostico_servidores` en ambos.
   Deja **Limit** vacío: el play comienza en `localhost` (el EE) y el Survey
   selecciona el destino. Deja deshabilitados **Privilege Escalation** y
   **Prompt on Launch** para variables libres.
6. **Survey.** Añade una pregunta obligatoria:
   - **Pregunta:** `IP del servidor`
   - **Answer variable name:** `diagnostico_ip`
   - **Tipo:** `Text`
   - **Longitud máxima:** `45`

   Habilita el Survey, guarda y pulsa **Launch**. Ingresa la IP de un host
   registrado y selecciona la credencial correspondiente si se solicita.

## Leer el resultado

Busca `diagnostico_servidor` en **Output** del job. También se publica como
artefacto con `set_stats`, bajo `artifacts.diagnostico_servidor` en el detalle
del job (`GET /api/v2/jobs/{id}/`).

En Linux, `sistema_operativo` y `version_so` muestran la distribución y su
versión (por ejemplo, `Ubuntu` y `24.04`), no la versión del kernel. En Windows,
el nombre incluye la edición si la cuenta puede consultarla; si no, muestra
`Windows`. `version_so` muestra la versión del sistema con el número de
compilación que informa Windows. Un dato no disponible se devuelve como `null`
y no impide consultar los servicios.

| Resultado | Qué significa |
| --- | --- |
| `ok` | Sesión confirmada. Devuelve `hostname`, `sistema_operativo`, `version_so`, `servicios_en_ejecucion` y `cantidad_servicios_visibles`. Una lista vacía indica que no se vieron servicios activos. |
| `ip_invalida`, `ip_no_inventariada`, `ip_ambigua` | La solicitud no identifica exactamente un servidor autorizado. |
| `puerto_invalido`, `transporte_invalido` | La configuración de gestión del host en el inventario no es válida. |
| `puerto_rechazado`, `timeout_red`, `sin_ruta`, `error_dns` | No se completó la prueba TCP. Un timeout no permite distinguir entre firewall, caída y otros problemas de red. |
| `credenciales`, `permisos`, `identidad_ssh`, `error_tls` | Se reconoció un rechazo de autenticación, permisos o verificación del servidor. |
| `error_protocolo`, `dependencias`, `timeout_remoto`, `fallo_conexion_remota` | El acceso no se completó; el código indica lo que se pudo identificar. |
| `error_hostname`, `error_servicios`, `servicios_incompletos` | No se pudo completar una consulta. Si el hostname ya se obtuvo, queda en el resultado. |

El job queda **Failed** cuando no se completa el diagnóstico, pero antes
imprime el código y el mensaje orientativo. Los códigos de sesión dependen
de lo que reporte SSH o WinRM: no siempre es posible saber si el usuario es
incorrecto, la clave/contraseña falló o una política negó el acceso.
La salida de la primera consulta SSH puede incluir el mensaje de OpenSSH
para distinguir esos casos. El artefacto solo conserva el diagnóstico
normalizado y no incluye credenciales ni los mensajes originales.

## Prueba sin AWX

Con las dependencias instaladas, un inventario real y acceso SSH configurado:

```bash
ansible-playbook -i inventories/diagnostico/hosts.yml playbooks/diagnostico_servidor.yml --syntax-check
ansible-playbook -i /ruta/hosts.yml playbooks/diagnostico_servidor.yml -e diagnostico_ip=192.0.2.10
python3 -B -m unittest discover -s tests -v
```

Reemplaza el inventario y la IP de ejemplo. En un laboratorio prueba una IP
correcta por plataforma y, por separado, una IP no registrada, un puerto
cerrado y una credencial de prueba rechazada.
