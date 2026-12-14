"""Validación de destino y clasificación de errores para el diagnóstico de AWX."""

import errno
import ipaddress
import json
import re
import socket
import sys


def normalizar_ip(valor):
    ip = ipaddress.ip_address(valor.strip())
    if "%" in str(ip):
        raise ValueError("No se admiten identificadores de zona IPv6")
    return ip


def seleccionar(ip, candidatos):
    try:
        objetivo = normalizar_ip(ip)
    except ValueError:
        return {"codigo": "ip_invalida", "ip": None}

    coincidencias = []
    for candidato in candidatos:
        try:
            if normalizar_ip(candidato["ip"]) == objetivo:
                coincidencias.append(candidato["nombre"])
        except ValueError:
            # Un nombre DNS requiere una IP de inventario explícita para el Survey.
            continue

    resultado = {"ip": str(objetivo)}
    if len(coincidencias) == 1:
        return {**resultado, "codigo": "ok", "inventario": coincidencias[0]}
    return {
        **resultado,
        "codigo": "ip_ambigua" if coincidencias else "ip_no_inventariada",
    }


def probar_tcp(destino, puerto):
    if not re.fullmatch(r"[0-9]{1,5}", puerto) or not 1 <= int(puerto) <= 65535:
        return "puerto_invalido"
    try:
        with socket.create_connection((destino, int(puerto)), timeout=5):
            return "ok"
    except socket.gaierror:
        return "error_dns"
    except TimeoutError:
        return "timeout_red"
    except OSError as error:
        return {
            errno.ECONNREFUSED: "puerto_rechazado",
            errno.ENETUNREACH: "sin_ruta",
            errno.EHOSTUNREACH: "sin_ruta",
        }.get(error.errno, "error_red")


# No se publican los mensajes originales de SSH/WinRM. Solo se usan como
# indicios; algunos servidores no revelan si rechazaron la cuenta o la clave.
FIRMAS = (
    ("identidad_ssh", r"host key verification failed|host identification has changed|no .* host key is known"),
    ("error_tls", r"certificate.verify.failed|certificate validation|sslerror|tlsv1 alert|wrong version number"),
    ("credenciales", r"credentials were rejected|authentication failed|authentication failure|permission denied \(|"
                     r"too many authentication failures|invalid credentials|(?:status code|code)\s*:?\s*401\b|"
                     r"\b401 unauthorized\b|password incorrect|invalid/incorrect (?:username/)?password|"
                     r"preauthentication failed"),
    ("dependencias", r"winrm or requests is not installed|requires sshpass|you must install the sshpass|"
                     r"no python interpreters found|python[^\n]*: not found|no module named|"
                     r"ansible(?:-core)? requires (?:a minimum of )?python"),
    ("permisos", r"access is denied|access denied|permission denied|e_accessdenied|not authorized|\b403 forbidden\b"),
    ("timeout_remoto", r"timed? out|timeout|expected time frame"),
    ("puerto_rechazado", r"connection refused|actively refused"),
    ("error_dns", r"could not resolve|name or service not known|name resolution"),
    ("sin_ruta", r"no route to host|network is unreachable"),
    ("error_protocolo", r"error reading ssh protocol|kex_exchange_identification|banner exchange|"
                        r"unable to negotiate|wsmanfault|connection reset|invalid content type"),
)


def clasificar(etapa, resultado):
    texto = "\n".join(
        str(resultado.get(campo, ""))
        for campo in ("msg", "stderr", "module_stderr", "exception")
    )
    for codigo, patron in FIRMAS:
        if re.search(patron, texto, flags=re.IGNORECASE):
            return codigo
    if resultado.get("unreachable"):
        return "fallo_conexion_remota"
    return f"error_{etapa}"


if __name__ == "__main__":
    accion, *argumentos = sys.argv[1:]
    if accion == "seleccionar":
        print(json.dumps(seleccionar(argumentos[0], json.load(sys.stdin))))
    elif accion == "tcp":
        print(json.dumps({"codigo": probar_tcp(*argumentos)}))
    elif accion == "clasificar":
        print(json.dumps({"codigo": clasificar(argumentos[0], json.load(sys.stdin))}))
    else:
        raise SystemExit("Acción de diagnóstico desconocida")
