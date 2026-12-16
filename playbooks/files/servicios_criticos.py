"""Diagnóstico local de unidades systemd y sus puertos, sin conexiones de red."""

import json
import os
from pathlib import Path
import re
import subprocess
import sys


UNIDAD = re.compile(r"[a-zA-Z0-9_@.:\\-]+\.service")
CLUSTER = re.compile(r"postgresql@([0-9]+(?:\.[0-9]+)?)-([a-zA-Z0-9_][a-zA-Z0-9_.-]*)\.service")
PROCESO = re.compile(r'\("(?:[^"\\]|\\.)*",pid=([0-9]+),fd=[0-9]+\)')
ESTADOS = {
    "active": "activo",
    "inactive": "inactivo",
    "failed": "fallido",
    "activating": "activando",
    "deactivating": "desactivando",
    "reloading": "recargando",
}


def ejecutar(*argumentos):
    try:
        return subprocess.run(
            argumentos, capture_output=True, encoding="utf-8", errors="replace",
            env={**os.environ, "LC_ALL": "C"}, timeout=5, check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None


def consultar_unidad(unidad):
    proceso = ejecutar(
        "systemctl", "--no-pager", "--no-ask-password", "show",
        "--property=LoadState,ActiveState,SubState,UnitFileState,ControlGroup", "--", unidad,
    )
    if proceso is None:
        return {}
    datos = dict(linea.split("=", 1) for linea in proceso.stdout.splitlines() if "=" in linea)
    # systemctl show puede devolver un código distinto de cero si no existe la unidad.
    if datos.get("LoadState") == "not-found" or (proceso.returncode == 0 and datos.get("LoadState")):
        return datos
    return {}


def leer_cgroup(pid):
    try:
        lineas = Path(f"/proc/{pid}/cgroup").read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeError):
        return None
    unificado = None
    for linea in lineas:
        campos = linea.split(":", 2)
        if len(campos) != 3 or not campos[2].startswith("/"):
            continue
        if "name=systemd" in campos[1].split(","):
            # En modo híbrido se prefiere la jerarquía explícita de systemd.
            return campos[2]
        if campos[0] == "0" and campos[1] == "":
            unificado = campos[2]
    return unificado


def consultar_sockets():
    proceso = ejecutar("ss", "-H", "-O", "-l", "-n", "-t", "-u", "-p")
    if proceso is None or proceso.returncode != 0:
        return [], False
    completo = os.geteuid() == 0 and not proceso.stderr.strip()
    sockets, cgroups = [], {}
    for linea in proceso.stdout.splitlines():
        if not linea.strip():
            continue
        partes = linea.split(maxsplit=6)
        if len(partes) < 6 or partes[0] not in ("tcp", "udp"):
            completo = False
            continue
        direccion, _, puerto = partes[4].rpartition(":")
        if not direccion or not puerto.isascii() or not puerto.isdecimal() or not 1 <= int(puerto) <= 65535:
            completo = False
            continue
        pids = PROCESO.findall(partes[6]) if len(partes) > 6 else []
        grupos = set()
        for pid in pids:
            if pid not in cgroups:
                cgroups[pid] = leer_cgroup(pid)
            grupos.add(cgroups[pid])
        if not grupos or None in grupos:
            completo = False
        sockets.append((partes[0], int(puerto), direccion.removeprefix("[").removesuffix("]"), grupos))
    return sockets, completo


def puertos_de_unidad(cgroup, sockets, completo):
    if not cgroup or cgroup == "/":
        return [], "no_determinado"
    puertos = {
        (protocolo, puerto, direccion)
        for protocolo, puerto, direccion, grupos in sockets
        if any(grupo and (grupo == cgroup or grupo.startswith(cgroup + "/")) for grupo in grupos)
    }
    estado = (
        ("detectados" if completo else "parcial")
        if puertos else ("sin_escuchas_ip_detectadas" if completo else "no_determinado")
    )
    return [
        {"protocolo": protocolo, "puerto": puerto, "direccion": direccion}
        for protocolo, puerto, direccion in sorted(puertos)
    ], estado


def descubrir_clusters():
    proceso = ejecutar("pg_lsclusters", "--no-header")
    if proceso is None or proceso.returncode != 0:
        return None
    unidades = []
    for linea in proceso.stdout.splitlines():
        if not linea.strip():
            continue
        partes = linea.split(maxsplit=2)
        if len(partes) < 3:
            return None
        unidad = f"postgresql@{partes[0]}-{partes[1]}.service"
        if not CLUSTER.fullmatch(unidad):
            return None
        if unidad not in unidades:
            unidades.append(unidad)
    return unidades


def politica_cluster(cluster):
    version, nombre = cluster.groups()
    try:
        contenido = (Path("/etc/postgresql") / version / nombre / "start.conf").read_text(encoding="utf-8")
    except (OSError, UnicodeError):
        return None
    politicas = [linea.partition("#")[0].strip() for linea in contenido.splitlines()]
    activas = [valor for valor in politicas if valor]
    return activas[0] if len(activas) == 1 and activas[0] in ("auto", "manual", "disabled") else None


def estado_arranque(habilitacion, politica=None, padre=None):
    if habilitacion in ("masked", "masked-runtime"):
        return "enmascarado" if habilitacion == "masked" else "enmascarado_en_sesion_actual"
    if politica == "disabled":
        return "bloqueado_por_cluster"
    if habilitacion == "enabled":
        return "habilitado"
    if politica == "auto" and padre == "enabled":
        return "habilitado_por_postgresql"
    if habilitacion == "enabled-runtime":
        return "solo_sesion_actual"
    if politica == "auto" and padre not in ("disabled", "masked", "masked-runtime"):
        return "no_determinado"
    if habilitacion in ("disabled", "linked", "linked-runtime"):
        return "no_habilitado_directamente"
    if habilitacion in ("static", "indirect", "generated", "alias", "transient"):
        return "por_dependencia_o_generado"
    return "no_determinado"


def catalogar(catalogos):
    if not isinstance(catalogos, list) or not catalogos:
        raise ValueError("Falta el catálogo por grupo.")
    entradas = {}
    for catalogo in catalogos:
        if not isinstance(catalogo, list) or not catalogo:
            raise ValueError("Declara una lista no vacía para cada grupo seleccionado.")
        for entrada in catalogo:
            if not isinstance(entrada, dict):
                raise ValueError("Cada entrada debe declarar servicio y unidad.")
            servicio = entrada.get("servicio")
            unidad = entrada.get("unidad")
            detectar = entrada.get("detectar_clusters_debian", False)
            if (not isinstance(servicio, str) or not servicio.strip()
                    or not isinstance(unidad, str) or not UNIDAD.fullmatch(unidad)
                    or not isinstance(detectar, bool) or (detectar and unidad != "postgresql.service")):
                raise ValueError("Usa un nombre, una unidad .service exacta y detección de clúster solo para postgresql.service.")
            clave = (servicio, unidad)
            if clave in entradas and entradas[clave] != detectar:
                raise ValueError("La misma unidad tiene configuraciones de detección incompatibles.")
            entradas[clave] = detectar
    return entradas


def diagnosticar(familia, catalogos):
    entradas = catalogar(catalogos)
    sockets, completo = consultar_sockets()
    unidades = {}
    informe = []

    def consultar(unidad):
        if unidad not in unidades:
            unidades[unidad] = consultar_unidad(unidad)
        return unidades[unidad]

    def crear(servicio, unidad):
        return {
            "servicio": servicio, "unidad": unidad,
            "estado": "no_determinado", "subestado_systemd": None,
            "arranque_automatico": "no_determinado", "habilitacion_systemd": None,
            "politica_cluster": None, "estado_puertos": "no_determinado", "puertos": [],
        }

    def agregar(servicio, unidad):
        fila = crear(servicio, unidad)
        datos = consultar(unidad)
        if datos.get("LoadState") == "not-found":
            fila.update(estado="no_instalado", arranque_automatico="no_aplica", estado_puertos="no_aplica")
        elif datos.get("LoadState") in ("loaded", "masked"):
            habilitacion = datos.get("UnitFileState") or None
            politica = padre = None
            cluster = CLUSTER.fullmatch(unidad) if familia == "Debian" else None
            if cluster:
                politica = politica_cluster(cluster)
                if politica == "auto":
                    padre = consultar("postgresql.service").get("UnitFileState")
            cgroup = datos.get("ControlGroup")
            estado = ESTADOS.get(datos.get("ActiveState"), "no_determinado")
            puertos, estado_puertos = puertos_de_unidad(cgroup, sockets, completo)
            if estado in ("inactivo", "fallido") and not cgroup:
                estado_puertos = "no_aplica"
            arranque = estado_arranque(habilitacion, politica, padre)
            if cluster and politica is None and habilitacion not in ("masked", "masked-runtime"):
                arranque = "no_determinado"
            fila.update(
                estado=estado, subestado_systemd=datos.get("SubState") or None,
                arranque_automatico=arranque, habilitacion_systemd=habilitacion,
                politica_cluster=politica, estado_puertos=estado_puertos, puertos=puertos,
            )
        else:
            fila["detalle"] = "No se pudo consultar la unidad en systemd."
        informe.append(fila)

    for (servicio, unidad), detectar in entradas.items():
        if familia != "Debian" or not detectar:
            agregar(servicio, unidad)
            continue
        clusters = descubrir_clusters()
        if clusters:
            for cluster in clusters:
                agregar(servicio, cluster)
        elif consultar(unidad).get("LoadState") == "not-found":
            agregar(servicio, unidad)
        else:
            fila = crear(servicio, unidad)
            if clusters is not None:
                fila.update(estado="sin_cluster", arranque_automatico="no_aplica", estado_puertos="no_aplica")
            else:
                fila["detalle"] = "No se pudieron identificar los clústeres con pg_lsclusters."
            informe.append(fila)
    return informe


if __name__ == "__main__":
    try:
        solicitud = json.load(sys.stdin)
        print(json.dumps(diagnosticar(solicitud["familia"], solicitud["catalogo"])))
    except ValueError as error:
        sys.exit(str(error))
