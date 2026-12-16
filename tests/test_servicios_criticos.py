import subprocess
import unittest
from unittest.mock import patch

from playbooks.files import servicios_criticos as sc


NGINX = {"servicio": "Nginx", "unidad": "nginx.service"}
POSTGRESQL = {
    "servicio": "PostgreSQL", "unidad": "postgresql.service", "detectar_clusters_debian": True,
}


def unidad(estado="active", habilitacion="enabled", cgroup="/system.slice/nginx.service"):
    return {
        "LoadState": "loaded", "ActiveState": estado, "SubState": "running" if cgroup else "dead",
        "ControlGroup": cgroup, "UnitFileState": habilitacion,
    }


class ServiciosCriticosTest(unittest.TestCase):
    def test_lee_tcp_udp_e_ipv6_y_asocia_solo_la_unidad_o_sus_subgrupos(self):
        salida = "\n".join((
            'tcp LISTEN 0 511 0.0.0.0:80 0.0.0.0:* users:(("nginx",pid=10,fd=7),("nginx",pid=11,fd=7))',
            'tcp LISTEN 0 511 0.0.0.0:80 0.0.0.0:* users:(("nginx",pid=10,fd=7))',
            'udp UNCONN 0 0 [::]:443 [::]:* users:(("nginx",pid=11,fd=8))',
            'tcp LISTEN 0 511 127.0.0.1:8080 0.0.0.0:* users:(("otro",pid=12,fd=8))',
        ))
        cgroup = "/system.slice/nginx.service"
        with (
            patch.object(sc, "ejecutar", return_value=subprocess.CompletedProcess([], 0, salida, "")),
            patch.object(sc.os, "geteuid", return_value=0),
            patch.object(sc, "leer_cgroup", side_effect={
                "10": cgroup, "11": cgroup + "/workers", "12": cgroup + "-otro",
            }.get) as leer,
        ):
            sockets, completo = sc.consultar_sockets()
        self.assertEqual(leer.call_count, 3)
        self.assertEqual(sc.puertos_de_unidad(cgroup, sockets, completo), ([
            {"protocolo": "tcp", "puerto": 80, "direccion": "0.0.0.0"},
            {"protocolo": "udp", "puerto": 443, "direccion": "::"},
        ], "detectados"))

    def test_puerto_sin_pid_no_se_atribuye_ni_se_declara_ausente(self):
        salida = "tcp LISTEN 0 128 0.0.0.0:80 0.0.0.0:*\n"
        with (
            patch.object(sc, "ejecutar", return_value=subprocess.CompletedProcess([], 0, salida, "")),
            patch.object(sc.os, "geteuid", return_value=0),
        ):
            sockets, completo = sc.consultar_sockets()
        self.assertEqual(sc.puertos_de_unidad("/system.slice/nginx.service", sockets, completo), (
            [], "no_determinado",
        ))

    def test_diferencia_escuchas_parciales_de_consulta_completa_sin_escuchas(self):
        cgroup = "/system.slice/nginx.service"
        sockets = [("tcp", 8081, "127.0.0.1", {cgroup})]
        self.assertEqual(sc.puertos_de_unidad(cgroup, sockets, False)[1], "parcial")
        self.assertEqual(sc.puertos_de_unidad(cgroup, [], True), ([], "sin_escuchas_ip_detectadas"))

    def test_lee_cgroup_systemd_hibrido_y_unificado(self):
        with patch.object(sc.Path, "read_text", return_value="1:name=systemd:/a\n0::/b\n"):
            self.assertEqual(sc.leer_cgroup(10), "/a")
        with patch.object(sc.Path, "read_text", return_value="0::/b\n2:cpu:/c\n"):
            self.assertEqual(sc.leer_cgroup(10), "/b")
        with patch.object(sc.Path, "read_text", side_effect=FileNotFoundError):
            self.assertIsNone(sc.leer_cgroup(10))

    def test_unidad_no_encontrada_es_distinta_de_error_de_consulta(self):
        for salida, esperado in (("LoadState=not-found\n", "not-found"), ("", None)):
            with (
                self.subTest(salida=salida),
                patch.object(sc, "ejecutar", return_value=subprocess.CompletedProcess([], 1, salida, "")),
            ):
                self.assertEqual(sc.consultar_unidad("nginx.service").get("LoadState"), esperado)

    @patch.object(sc, "consultar_sockets", return_value=([], False))
    def test_arranque_y_estado_actual_son_independientes(self, _):
        with patch.object(sc, "consultar_unidad", return_value=unidad(habilitacion="disabled")):
            fila, = sc.diagnosticar("RedHat", [[NGINX]])
        self.assertEqual(fila["estado"], "activo")
        self.assertEqual(fila["arranque_automatico"], "no_habilitado_directamente")
        self.assertEqual(fila["estado_puertos"], "no_determinado")
        with patch.object(sc, "consultar_unidad", return_value=unidad(estado="inactive", cgroup="")):
            fila, = sc.diagnosticar("RedHat", [[NGINX]])
        self.assertEqual(fila["estado"], "inactivo")
        self.assertEqual(fila["arranque_automatico"], "habilitado")
        self.assertEqual(fila["estado_puertos"], "no_aplica")

    @patch.object(sc, "consultar_sockets", return_value=([], False))
    def test_reporta_faltante_sin_confundirlo_con_error(self, _):
        with patch.object(sc, "consultar_unidad", return_value={"LoadState": "not-found"}):
            fila, = sc.diagnosticar("RedHat", [[NGINX]])
        self.assertEqual(fila["estado"], "no_instalado")
        with patch.object(sc, "consultar_unidad", return_value={}):
            fila, = sc.diagnosticar("RedHat", [[NGINX]])
        self.assertEqual(fila["estado"], "no_determinado")

    @patch.object(sc, "consultar_sockets", return_value=([], True))
    def test_postgresql_debian_reporta_instancias_y_no_la_unidad_general(self, _):
        unidades = {
            "postgresql.service": unidad(),
            "postgresql@16-main.service": unidad(habilitacion="disabled", cgroup="/system.slice/postgres"),
            "postgresql@17-pruebas.service": unidad(estado="inactive", habilitacion="disabled", cgroup=""),
        }
        with (
            patch.object(sc, "consultar_unidad", side_effect=unidades.get),
            patch.object(sc, "descubrir_clusters", return_value=list(unidades)[1:]),
            patch.object(sc, "politica_cluster", side_effect=["auto", "manual"]),
        ):
            principal, pruebas = sc.diagnosticar("Debian", [[POSTGRESQL]])
        self.assertEqual(principal["unidad"], "postgresql@16-main.service")
        self.assertEqual(principal["estado"], "activo")
        self.assertEqual(principal["arranque_automatico"], "habilitado_por_postgresql")
        self.assertEqual(pruebas["estado"], "inactivo")
        self.assertEqual(pruebas["arranque_automatico"], "no_habilitado_directamente")

    @patch.object(sc, "consultar_sockets", return_value=([], False))
    def test_postgresql_debian_no_usa_estado_general_si_falla_la_deteccion(self, _):
        with (
            patch.object(sc, "consultar_unidad", return_value=unidad()),
            patch.object(sc, "descubrir_clusters", return_value=None),
        ):
            fila, = sc.diagnosticar("Debian", [[POSTGRESQL]])
        self.assertEqual(fila["estado"], "no_determinado")

    def test_descubrimiento_usa_version_y_nombre_no_puerto_preconfigurado(self):
        salida = "16 main 5432 down postgres /datos /logs\n17 pruebas-1 5999 online postgres /datos /logs\n"
        with patch.object(sc, "ejecutar", return_value=subprocess.CompletedProcess([], 0, salida, "")):
            self.assertEqual(sc.descubrir_clusters(), [
                "postgresql@16-main.service", "postgresql@17-pruebas-1.service",
            ])

    def test_arranque_temporal_unidades_enmascaradas_y_politica_del_cluster(self):
        for argumentos, esperado in (
            (("enabled-runtime",), "solo_sesion_actual"),
            (("masked", "auto", "enabled"), "enmascarado"),
            (("enabled", "disabled"), "bloqueado_por_cluster"),
            (("static",), "por_dependencia_o_generado"),
        ):
            with self.subTest(argumentos=argumentos):
                self.assertEqual(sc.estado_arranque(*argumentos), esperado)
        with patch.object(sc.Path, "read_text", return_value="# comentario\nmanual # comentario\n"):
            self.assertEqual(sc.politica_cluster(sc.CLUSTER.fullmatch("postgresql@16-main.service")), "manual")

    def test_catalogo_exige_unidades_exactas_y_deduplica_entradas(self):
        self.assertEqual(sc.catalogar([[NGINX], [NGINX]]), {("Nginx", "nginx.service"): False})
        for invalido in ([[]], [[{**NGINX, "unidad": "*.service"}]], [[{**NGINX, "unidad": "nginx.socket"}]]):
            with self.subTest(invalido=invalido), self.assertRaises(ValueError):
                sc.catalogar(invalido)
