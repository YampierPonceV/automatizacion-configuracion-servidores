import errno
import socket
import unittest
from unittest.mock import patch

from playbooks.files.diagnostico_red import clasificar, probar_tcp, seleccionar


class DiagnosticoRedTest(unittest.TestCase):
    def test_selecciona_una_ip_ipv6_aunque_se_escriba_de_distinta_forma(self):
        resultado = seleccionar(" 2001:0db8:0::1 ", [{"nombre": "linux01", "ip": "2001:db8::1"}])
        self.assertEqual(resultado, {"ip": "2001:db8::1", "codigo": "ok", "inventario": "linux01"})

    def test_no_selecciona_nombres_ips_ausentes_o_duplicados(self):
        host = {"nombre": "linux01", "ip": "192.0.2.10"}
        casos = (
            ("linux01", [host], "ip_invalida"),
            ("192.0.2.99", [host], "ip_no_inventariada"),
            ("192.0.2.10", [host, {**host, "nombre": "linux02"}], "ip_ambigua"),
        )
        for ip, hosts, codigo in casos:
            with self.subTest(codigo=codigo):
                self.assertEqual(seleccionar(ip, hosts)["codigo"], codigo)

    @patch("playbooks.files.diagnostico_red.socket.create_connection")
    def test_tcp_solo_utiliza_el_destino_y_puerto_configurados(self, conectar):
        self.assertEqual(probar_tcp("linux01", "2222"), "ok")
        self.assertEqual(probar_tcp("linux01", "65536"), "puerto_invalido")
        conectar.assert_called_once_with(("linux01", 2222), timeout=5)

    @patch("playbooks.files.diagnostico_red.socket.create_connection")
    def test_tcp_distingue_rechazo_timeout_dns_y_ruta(self, conectar):
        casos = (
            (ConnectionRefusedError(errno.ECONNREFUSED, "refused"), "puerto_rechazado"),
            (TimeoutError(), "timeout_red"),
            (socket.gaierror(), "error_dns"),
            (OSError(errno.EHOSTUNREACH, "unreachable"), "sin_ruta"),
        )
        for error, codigo in casos:
            with self.subTest(codigo=codigo):
                conectar.side_effect = error
                self.assertEqual(probar_tcp("linux01", "22"), codigo)

    def test_clasifica_los_errores_remotos_sin_incluir_el_mensaje(self):
        casos = (
            ("hostname", {"msg": "Permission denied (publickey)."}, "credenciales"),
            ("hostname", {"msg": "the specified credentials were rejected by the server"}, "credenciales"),
            ("hostname", {"msg": "Host key verification failed."}, "identidad_ssh"),
            ("hostname", {"msg": "SSLError: CERTIFICATE_VERIFY_FAILED"}, "error_tls"),
            ("servicios", {"msg": "Access is denied."}, "permisos"),
            ("hostname", {"msg": "error inesperado", "unreachable": True}, "fallo_conexion_remota"),
            ("servicios", {"msg": "error inesperado"}, "error_servicios"),
        )
        for etapa, respuesta, codigo in casos:
            with self.subTest(codigo=codigo):
                self.assertEqual(clasificar(etapa, respuesta), codigo)
