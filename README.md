# Aprovisionamiento de servidores con Ansible

Configura la base Linux y aplica solo los servicios asignados a cada host en el
inventario. El repositorio no contiene instaladores propietarios ni credenciales.

| Rol | Grupo | Qué hace |
| --- | --- | --- |
| `base` | `managed` | Instala paquetes base, establece la zona horaria y, si se declaran, crea grupos, cuentas y claves SSH. |
| `nginx` | `nginx` | Instala y habilita Nginx; puede añadir un sitio HTTP de prueba. |
| `apache` | `apache` | Instala y habilita Apache (`apache2` o `httpd`); puede añadir un sitio HTTP de prueba. |
| `jboss` | `jboss` | Instala JBoss EAP desde su ZIP oficial y lo arranca en modo standalone con systemd. |
| `weblogic` | `weblogic` | Instala WebLogic en modo silencioso. Opcionalmente habilita el AdminServer de un dominio ya creado. |
| `postgresql` | `postgresql` | Instala e inicia el clúster local de la distribución; puede crear roles de aplicación y bases de datos. |

## Estructura

```text
site.yml              # Aplica base y todos los servicios por grupo
ansible.cfg
requirements.yml      # Colecciones de Ansible
inventories/example/  # Inventario editable y variables de grupo
inventories/diagnostico/ # Inventario de ejemplo para diagnóstico Linux/Windows
playbooks/            # Un playbook por componente
roles/                # Valores por defecto, tareas y, según el rol, plantillas y handlers
artifacts/            # Ubicación opcional para instaladores locales
```

## Primer uso

Necesitas `ansible-core` 2.19 o 2.20 en el controlador. Los destinos deben tener
SSH, Python compatible con esa versión de Ansible, systemd, acceso a los
repositorios de paquetes y una cuenta con permisos para usar `sudo`. Los roles
con paquetes de distribución apuntan a Debian 12+, Ubuntu 22.04+ y RHEL 9+
o compatibles. Usa el Python de la distribución para los módulos que dependen
de bibliotecas instaladas por el gestor de paquetes.
Para JBoss EAP y WebLogic, verifica además la matriz de soporte del fabricante
para la versión de Linux y Java que usarás.

Desde la raíz del proyecto:

```bash
ansible-galaxy collection install -r requirements.yml
cp -R inventories/example inventories/lab
```

1. Reemplaza las direcciones de documentación en `inventories/lab/hosts.yml` y
   deja en el inventario solo los servidores que quieras administrar. Usa
   `base_only` para hosts sin servicios adicionales. No pongas un host en
   `nginx` y `apache` a la vez: ambos usan el puerto 80.
2. Ajusta `ansible_user` y las opciones de cada servicio en
   `inventories/lab/group_vars/`. Conserva activa la comprobación de claves SSH
   y verifica las huellas de los servidores antes de aceptarlas.
3. Comprueba la sintaxis y los destinos. Luego prueba con un grupo de laboratorio:

```bash
ansible-playbook -i inventories/lab/hosts.yml site.yml --syntax-check
ansible-playbook -i inventories/lab/hosts.yml site.yml --list-hosts
ansible -i inventories/lab/hosts.yml nginx -m ansible.builtin.ping
ansible-playbook -i inventories/lab/hosts.yml site.yml --limit nginx --check --diff
ansible-playbook -i inventories/lab/hosts.yml site.yml --limit nginx
```

`--check` es una vista previa parcial: no transfiere ni ejecuta instaladores
propietarios, ni aplica las claves SSH o los recursos de PostgreSQL. Tampoco
garantiza que un servicio pueda arrancar. Si `sudo` pide contraseña, agrega
`--ask-become-pass`. Ejecuta `site.yml` sin `--limit` solo cuando hayas revisado
todos los grupos y sus variables. Puedes ejecutar un servicio individual, por
ejemplo `ansible-playbook -i inventories/lab/hosts.yml playbooks/postgresql.yml`;
en ese caso la configuración base no se aplica.

## Diagnóstico de servidores desde AWX

`playbooks/diagnostico_servidor.yml` recibe una IP del inventario, prueba la
conexión SSH o WinRM y devuelve el hostname, el sistema operativo con su
versión y los servicios en ejecución.
Es de solo lectura e independiente de `site.yml`. Consulta la
[guía de configuración y errores para AWX](docs/diagnostico-awx.md).

`playbooks/servicios_criticos.yml` es un diagnóstico independiente para Linux.
Recibe una IP en `servicios_criticos_ip`, selecciona un servidor del inventario
y consulta Nginx, PostgreSQL, JBoss EAP y WebLogic según los grupos del host.
Reporta su estado actual, configuración de arranque y puertos en escucha
que se pueden atribuir a cada unidad. Consulta la
[guía de servicios críticos en AWX](docs/servicios-criticos-awx.md).

## Configuración por servicio

### Nginx y Apache

`nginx_site_enabled` y `apache_site_enabled` habilitan un sitio de prueba
independiente, sin reemplazar los sitios del paquete. Al cambiar el sitio,
Ansible valida la configuración completa antes de recargar el servicio.
Para probar los sitios del inventario de ejemplo, ejecuta en el servidor
correspondiente:

```bash
curl -H 'Host: nginx.example.invalid' http://127.0.0.1/
curl -H 'Host: apache.example.invalid' http://127.0.0.1/
```

Los paquetes web pueden escuchar en la red según sus valores de fábrica.
Revisa TLS y el acceso al puerto 80 antes de exponerlos.

### JBoss EAP

1. Descarga el ZIP oficial (no el instalador JAR) con tu cuenta de Red Hat. En
   `group_vars/jboss.yml`, define `jboss_archive_src` con la ruta absoluta en
   el controlador, `jboss_archive_sha256` con el SHA-256 verificado y
   `jboss_archive_root` con el directorio raíz dentro del ZIP (por ejemplo,
   `jboss-eap-8.1`).
2. El rol usa OpenJDK 17 del sistema por defecto. Si la versión certificada
   requiere otro JDK, ajusta `jboss_java_packages` y/o `jboss_java_home`
   (ruta de `JAVA_HOME` en el destino). Con un JDK ya instalado, puedes
   establecer `jboss_java_packages: []`.
3. Tras ejecutar el playbook, revisa `systemctl status jboss-eap` o
   `journalctl -u jboss-eap` en el destino. Los binarios están en `/opt/jboss`
   y el estado de standalone en `/var/lib/jboss-eap/standalone` por defecto.

Tanto la aplicación como la administración escuchan en loopback de fábrica.
Puedes cambiar la interfaz de la aplicación con `jboss_bind_address`; el
playbook no expone la interfaz de administración.

### Oracle WebLogic Server

1. Prepara el destino según los requisitos de Oracle, con un JDK certificado.
   Extrae del medio oficial el JAR genérico de WebLogic Server (por ejemplo,
   `fmw_14.1.2.0.0_wls.jar`).
2. Configura `weblogic_installer_src` y `weblogic_installer_sha256` con la ruta
   absoluta del JAR en el controlador y el SHA-256 verificado. Define
   `weblogic_java_home` con el `JAVA_HOME` del destino. El rol instala como
   usuario `weblogic` y usa un Oracle Home e inventario dedicados bajo
   `/opt/weblogic`.
3. Para iniciar WebLogic, crea y configura un dominio con WLST o con el
   asistente de Oracle, como el mismo usuario de servicio. Configura la red,
   TLS y una identidad de arranque. Después define `weblogic_domain_home`
   y vuelve a ejecutar `playbooks/weblogic.yml`. El rol espera un servidor
   llamado `AdminServer` con `servers/AdminServer/security/boot.properties`
   propiedad del usuario `weblogic`, modo `0600`. Comprueba el arranque con
   `systemctl status weblogic` y `journalctl -u weblogic`.

No se crea el dominio, Node Manager ni servidores administrados. Dejar
`weblogic_domain_home` vacío omite la configuración de systemd; no detiene
un servicio previamente creado. Consulta la
[guía oficial de instalación de WebLogic](https://docs.oracle.com/en/middleware/fusion-middleware/weblogic-server/14.1.2/wlsig/installing-oracle-weblogic-server-coherence-software.html).

### PostgreSQL y secretos

Se usa el clúster por defecto del paquete y se verifica la conexión local como
`postgres`. El rol no modifica `listen_addresses`, `pg_hba.conf` ni el firewall.
Para añadir una base y su propietario, descomenta y adapta el ejemplo en
`group_vars/postgresql/main.yml`.

Guarda `vault_postgresql_app_password` en un archivo cifrado, no en las
variables en texto plano:

```bash
ansible-vault create inventories/lab/group_vars/postgresql/vault.yml
ansible-playbook -i inventories/lab/hosts.yml playbooks/postgresql.yml --ask-vault-pass
```

El archivo se carga automáticamente para el grupo `postgresql`. El rol no
imprime los valores de contraseña. Puedes comprobar la base desde el destino
con `sudo -u postgres psql -c '\l'`.

## Límites

No se cambian las reglas de firewall, SSH o SELinux ni se programan reinicios
o actualizaciones del sistema. Los roles de middleware no actualizan ni
parchean una instalación existente. Si una instalación de Oracle falla dejando
el Oracle Home no vacío, revísalo antes de reintentar; el rol no lo sobrescribe.
No se configuran copias de seguridad, alta disponibilidad ni TLS para los sitios
de ejemplo. Prepara esas medidas antes de un despliegue de producción.
