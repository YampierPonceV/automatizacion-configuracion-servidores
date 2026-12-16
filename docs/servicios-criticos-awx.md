# Servicios críticos de Linux desde AWX

`playbooks/servicios_criticos.yml` recibe una IPv4 o IPv6 en
`servicios_criticos_ip` y selecciona un único servidor de los grupos
`nginx`, `postgresql`, `jboss` y `weblogic`. Si la IP no es válida, no está
inventariada en esos grupos o coincide con varios hosts, falla antes de
contactar a un destino. Un host en varios grupos recibe un solo reporte con
los servicios de esos grupos. Apache, Windows y los despliegues en
contenedores no están cubiertos.

La consulta usa SSH y lee información de systemd y los sockets IP del
servidor. No instala paquetes, no cambia la configuración de arranque, no
reinicia servicios ni abre conexiones a los puertos de aplicación.

## Configuración en AWX

1. **Project y Execution Environment.** Sincroniza la rama del repositorio
   con el playbook. Usa un EE con `ansible-core` 2.19 o 2.20 y un cliente
   OpenSSH. Los servidores necesitan Linux con systemd y Python compatible.
   `ss` (de `iproute2` o `iproute`) se ejecuta en el servidor, no en el EE.
2. **Inventory.** Asigna los servidores a sus grupos de servicio. Copia el
   catálogo `servicios_criticos_por_grupo` de
   [`inventories/example/group_vars/managed.yml`](../inventories/example/group_vars/managed.yml)
   a las variables del grupo padre `managed` (o a las variables del inventario
   en AWX) y adapta los nombres de unidad. No copies las direcciones ficticias
   del ejemplo. Usa la IP del host en `ansible_host`; si conectas por un
   FQDN, define `diagnostico_ip_inventario` con la IP que se ingresará en la
   encuesta. La conexión seguirá usando el endpoint del inventario. Reserva
   `localhost` para el entorno de ejecución y conserva la verificación de
   claves SSH.
3. **Credentials.** Usa una credencial tipo **Machine** de SSH. La consulta
   funciona sin `sudo`, pero `ss` puede ocultar los procesos de otros usuarios
   y, por tanto, sus puertos. Si está autorizado y necesitas mayor visibilidad,
   define `servicios_criticos_usar_sudo: true` en el inventario y configura la
   credencial para elevación. Solo la tarea de consulta solicita elevación.
4. **Job Template.** Crea `Consultar servicios críticos` con
   **Job Type: Run**, el inventario, proyecto, credencial y EE anteriores, y
   el playbook `playbooks/servicios_criticos.yml`, no `site.yml`. Deja
   **Limit** vacío para que la selección inicial se ejecute en `localhost`.
   No habilites las variables libres en **Prompt on Launch**.
5. **Survey.** Agrega una pregunta obligatoria **IP del servidor**, tipo
   **Text**, con **Answer variable name** `servicios_criticos_ip` y longitud
   máxima de `45`. Habilita la encuesta y usa **Launch** con la IP de un host
   de laboratorio.

Por defecto, en Debian y Ubuntu se descubren los clústeres PostgreSQL con
`pg_lsclusters` y se consulta la unidad de cada clúster: la unidad general
puede aparecer activa sin que una instancia esté ejecutándose. Se lee
`start.conf` para distinguir la política `auto`, `manual` o `disabled`
del clúster. En RHEL y compatibles se consulta la unidad exacta del catálogo.
Para seleccionar instancias concretas, declara una entrada por unidad, por
ejemplo `postgresql@16-main.service` o `postgresql-16.service` según el paquete,
y omite `detectar_clusters_debian`. WebLogic solo se reporta como unidad
presente si existe el servicio systemd, que el rol configura para un dominio
preexistente.

## Interpretar el resultado

En **Output** se imprime un reporte con la IP consultada, el hostname y los
servicios del host seleccionado. El Job también publica
`artifacts.servicios_criticos` en `GET /api/v2/jobs/{id}/`, con el nombre de
inventario de cada host como clave. Cada fila separa:

- **`estado`:** `activo`, `inactivo`, `fallido`, un estado transitorio,
  `no_instalado` (unidad no registrada, no significa necesariamente que el
  paquete no exista), `sin_cluster` o `no_determinado`. Un servicio inactivo
  o ausente se informa como dato y no hace fallar el job.
- **`arranque_automatico`:** distingue habilitación persistente, solo para
  la sesión actual, arranque mediante la unidad general de PostgreSQL y
  unidades enmascaradas o bloqueadas. `no_habilitado_directamente` no descarta
  un arranque por dependencias; `por_dependencia_o_generado` no confirma por
  sí solo que arrancará. Se incluye el valor original `habilitacion_systemd`.
  Aun cuando esté habilitado, no se comprueba si arrancará correctamente.
- **`puertos`:** dirección local, protocolo TCP o UDP y puerto numérico
  atribuidos a procesos de la unidad. `estado_puertos: parcial` significa que
  se encontraron algunos, pero no se pudo confirmar que la lista esté
  completa; `no_determinado` no significa que no haya puertos. Si `ss` no
  está disponible, el estado de la unidad se sigue reportando. No se
  incluyen sockets Unix ni se verifica acceso desde fuera, firewall o salud
  de las aplicaciones.

## Verificación en laboratorio

```bash
ansible-playbook -i inventories/example/hosts.yml playbooks/servicios_criticos.yml --syntax-check
ansible-playbook -i /ruta/hosts.yml playbooks/servicios_criticos.yml -e servicios_criticos_ip=192.0.2.11
python3 -B -m unittest discover -s tests -v
```

Reemplaza la IP de ejemplo por la de un host real. Comprueba que el reporte
solo incluya ese servidor y prueba también una IP no registrada y una IP
duplicada, que deben rechazarse antes de la consulta remota. Revisa el
resultado de un servicio activo, otro deshabilitado para arranque y una
escucha en un puerto no predeterminado.
