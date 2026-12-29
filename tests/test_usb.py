"""Mock serial exercises including fragmented/noisy replies and no replay."""
import importlib.util
from pathlib import Path
import sys
from types import ModuleType
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]/"custom_components/meshchile_notify"
PACKAGE="usb_fixture"
pkg=ModuleType(PACKAGE)
pkg.__path__=[str(ROOT)]
sys.modules[PACKAGE]=pkg

def load(name):
    fullname=PACKAGE+"."+name
    spec=importlib.util.spec_from_file_location(fullname,ROOT/(name+".py"))
    module=importlib.util.module_from_spec(spec)
    sys.modules[fullname]=module
    spec.loader.exec_module(module)
    return module

protocol=load("protocol")
usb_protocol=load("usb_protocol")
transport_stub=ModuleType(PACKAGE+".transport")
class TransportError(Exception):
    pass
transport_stub.TransportError=TransportError
sys.modules[transport_stub.__name__]=transport_stub

serial=ModuleType("serial")
class SerialException(OSError):
    pass
serial.SerialException=SerialException


class FakePort:
    instances=[]
    hashtag="ha-alertas"
    psk="01" * 16
    omit_config_ack=False
    reply=b"  -> OK - test sent, but automatic alerts are OFF (run 'set alert on')\r\n"
    blocked=False
    boot_attempts=0
    def __init__(self, **kwargs):
        self.kwargs=kwargs
        self.port=None
        self.is_open=False
        self.dtr=True
        self.rts=True
        self.rx=bytearray()
        self.writes=[]
        self.version_commands=0
        self.instances.append(self)
    def open(self):
        if self.blocked:
            raise SerialException("port busy")
        self.is_open=True
    def close(self):
        self.is_open=False
    def reset_input_buffer(self):
        self.rx.clear()
    @property
    def in_waiting(self):
        return len(self.rx)
    def write(self,raw):
        self.writes.append(raw)
        command=raw.decode().strip()
        if command=="ver":
            self.version_commands += 1
            if self.version_commands <= self.boot_attempts:
                if self.version_commands == 1:
                    self.rx.extend(b"Firmware: v1.18.0-example-observer\r\nRepeater ID: fixture\r\n")
            else:
                self.rx.extend(b"U: RX, len=55\r\nver\r\n  -> v1.18.0-example-observer\r\n")
        elif command=="get alert.hashtag":
            self.rx.extend(("get alert.hashtag\r\n  -> > #"+self.hashtag+"\r\n").encode())
        elif command=="get alert.psk":
            self.rx.extend(("get alert.psk\r\n  -> > "+self.psk+"\r\n").encode())
        elif command.startswith("set alert.psk "):
            type(self).psk=command.split()[-1].upper()
            type(self).hashtag="(unset)"
            # The CLI may echo the raw key. The application never logs it.
            self.rx.extend(raw + b"\n")
            if not self.omit_config_ack:
                self.rx.extend(b"  -> OK - alert.psk updated\r\n")
        elif command.startswith("set alert.hashtag "):
            type(self).hashtag=command.split()[-1]
            if not self.omit_config_ack:
                self.rx.extend(("  -> OK - alert.hashtag: "+self.hashtag+"\r\n").encode())
        elif command.startswith("alert test "):
            self.rx.extend(b"U: TX, len=53\r\n")
            self.rx.extend(self.reply)
        return len(raw)
    def read(self,size):
        count=min(size,7)
        data=bytes(self.rx[:count])
        del self.rx[:count]
        return data

serial.Serial=FakePort
with patch.dict(sys.modules,{"serial":serial}):
    usb_transport=load("usb_transport")

BASE={"serial_port":"/dev/ttyUSB1","usb_channel":"ha-alertas","verify_hashtag":True,"max_bytes":100}

class ProtocolTest(unittest.TestCase):
    def test_usb_config(self):
        cfg=usb_protocol.validate_usb_config(BASE)
        self.assertEqual(cfg["channels"],"ha-alertas")
        self.assertEqual(cfg["transport"],"usb")
        cfg=usb_protocol.validate_usb_config({**BASE,"serial_port":"/dev/serial/by-id/usb-CP210x-if00","usb_channel":"#ha-alertas"})
        self.assertEqual(cfg["usb_channel"],"ha-alertas")
        for port in ["/etc/passwd","/dev/tty","/dev/serial/by-id/../x"]:
            with self.assertRaises(protocol.ProtocolError):
                usb_protocol.validate_usb_config({**BASE,"serial_port":port})
    def test_command(self):
        self.assertEqual(usb_protocol.build_alert_command(BASE,"ha-alertas","Puerta abierta","Aviso"),
                         "alert test Aviso: Puerta abierta")
    def test_non_printable_and_other_channel(self):
        for text in ("","\rreboot","hello\nset alert on","x\x00","a\x1b"):
            with self.assertRaises(protocol.ProtocolError):
                usb_protocol.build_alert_command(BASE,"ha-alertas",text)
        with self.assertRaises(protocol.ProtocolError):
            usb_protocol.build_alert_command(BASE,"bots","hello")
    def test_utf8_limit(self):
        cfg={**BASE,"max_bytes":4}
        self.assertEqual(usb_protocol.build_alert_command(cfg,"ha-alertas","áá"),"alert test áá")
        with self.assertRaises(protocol.ProtocolError):
            usb_protocol.build_alert_command(cfg,"ha-alertas","😀x")
    def test_response_parser(self):
        self.assertEqual(usb_protocol.parse_alert_reply(" -> OK - alert sent"),"ok")
        self.assertEqual(usb_protocol.parse_alert_reply(" -> OK - test sent, but automatic alerts are OFF"),"ok")
        self.assertEqual(usb_protocol.parse_alert_reply(" -> Error: alert send failed"),"error")
        self.assertIsNone(usb_protocol.parse_alert_reply("16:06:20 - U: TX, len=53"))
        self.assertEqual(usb_protocol.parse_hashtag("  -> > #ha-alertas"),"ha-alertas")


    def test_private_selection_does_not_persist_key(self):
        key="ab"*16
        cfg, secret, apply=usb_protocol.validate_usb_selection(
            {**BASE, "psk":key, "apply_channel":True}, "private")
        self.assertEqual(secret,key)
        self.assertTrue(apply)
        self.assertEqual(cfg["channel_kind"],"private")
        self.assertNotIn("psk",cfg)
        self.assertNotIn("apply_channel",cfg)
        self.assertNotIn(key,str(cfg))
        self.assertEqual(cfg["psk_fingerprint"],usb_protocol.psk_fingerprint(key.upper()))

    def test_invalid_psk_rejected(self):
        for key in ["short", "z"*32, "aa"*15+"\n"+"bb"]:
            with self.assertRaises(protocol.ProtocolError):
                usb_protocol.validate_usb_selection({**BASE,"psk":key},"private")

    def test_hashtag_selection(self):
        cfg, secret, apply=usb_protocol.validate_usb_selection(
            {**BASE,"usb_channel":"#new-alerts"},"hashtag")
        self.assertEqual(cfg["usb_channel"],"new-alerts")
        self.assertIsNone(secret)
        self.assertFalse(apply)
        for name in ("Public","#test","#bot"):
            with self.assertRaises(protocol.ProtocolError):
                usb_protocol.validate_usb_selection({**BASE,"usb_channel":name},"hashtag")

    def test_psk_parser_masks_secret(self):
        key="ab"*16
        result=usb_protocol.parse_psk_fingerprint(" -> > "+key.upper())
        self.assertNotEqual(result,key)
        self.assertEqual(result,usb_protocol.psk_fingerprint(key))
        self.assertEqual(usb_protocol.parse_psk_fingerprint(" -> > (unset)"),"")
        self.assertIsNone(usb_protocol.parse_psk_fingerprint("set alert.psk "+key))


class TransportTest(unittest.TestCase):
    def setUp(self):
        FakePort.instances.clear()
        FakePort.blocked=False
        FakePort.boot_attempts=0
        FakePort.hashtag="ha-alertas"
        FakePort.psk="01"*16
        FakePort.omit_config_ack=False
        FakePort.reply=b" -> OK - test sent, but automatic alerts are OFF\r\n"
        self.sleep=patch.object(usb_transport.time,"sleep",return_value=None)
        self.sleep.start()
        self.addCleanup(self.sleep.stop)
    def test_config_check_no_rf(self):
        usb_transport.check_usb(BASE)
        p=FakePort.instances[-1]
        self.assertEqual(p.writes,[b"ver\r",b"get alert.hashtag\r"])
        self.assertFalse(p.is_open)
        self.assertFalse(p.dtr)
        self.assertFalse(p.rts)
        self.assertTrue(p.kwargs["exclusive"])
    def test_send_one_command_with_noisy_fragmented_ack(self):
        usb_transport.publish_usb(BASE,"alert test Hello")
        p=FakePort.instances[-1]
        self.assertEqual(p.writes,[b"ver\r",b"get alert.hashtag\r",b"alert test Hello\r"])
        self.assertFalse(p.is_open)
    def test_wrong_channel_blocks_send(self):
        FakePort.hashtag="Other"
        with self.assertRaises(TransportError):
            usb_transport.publish_usb(BASE,"alert test Hello")
        self.assertEqual(len(FakePort.instances[-1].writes),2)
    def test_private_channel_opt_out(self):
        FakePort.hashtag="unset"
        usb_transport.publish_usb({**BASE,"verify_hashtag":False},"alert test Hello")
        self.assertEqual(FakePort.instances[-1].writes,[b"ver\r",b"alert test Hello\r"])
    def test_error_no_replay(self):
        FakePort.reply=b" -> Error: alert send failed\r\n"
        with self.assertRaises(TransportError):
            usb_transport.publish_usb(BASE,"alert test Hello")
        self.assertEqual(len(FakePort.instances[-1].writes),3)
    def test_missing_ack_no_replay(self):
        FakePort.reply=b""
        with patch.object(usb_transport,"REPLY_TIMEOUT",.01):
            with self.assertRaises(TransportError):
                usb_transport.publish_usb(BASE,"alert test Hello")
        self.assertEqual(len(FakePort.instances[-1].writes),3)
    def test_busy_port(self):
        FakePort.blocked=True
        with self.assertRaises(TransportError):
            usb_transport.check_usb(BASE)
        self.assertEqual(FakePort.instances[-1].writes,[])
    def test_reject_invalid_raw_command(self):
        for command in ("reboot","alert test x\rreboot"):
            with self.assertRaises(TransportError):
                usb_transport.publish_usb(BASE,command)
        self.assertEqual(FakePort.instances,[])

    def test_waits_for_cli_after_boot_banner(self):
        FakePort.boot_attempts=2
        with patch.object(usb_transport,"PROBE_TIMEOUT",.005):
            usb_transport.check_usb(BASE)
        port=FakePort.instances[-1]
        self.assertEqual(port.writes,[b"ver\r",b"ver\r",b"ver\r",b"get alert.hashtag\r"])

    def test_persistent_port_for_two_messages(self):
        connection=usb_transport.UsbConnection(BASE)
        try:
            connection.check()
            self.assertTrue(FakePort.instances[-1].is_open)
            connection.send("alert test First")
            connection.send("alert test Second")
            self.assertEqual(len(FakePort.instances),1)
            self.assertEqual(FakePort.instances[-1].writes,
                [b"ver\r",b"get alert.hashtag\r",
                 b"get alert.hashtag\r",b"alert test First\r",
                 b"get alert.hashtag\r",b"alert test Second\r"])
        finally:
            connection.close()
        self.assertFalse(FakePort.instances[-1].is_open)

    def test_revalidate_same_port_without_opening(self):
        connection=usb_transport.UsbConnection(BASE)
        try:
            connection.check()
            connection.check({**BASE,"verify_hashtag":False})
            self.assertEqual(len(FakePort.instances),1)
            self.assertEqual(FakePort.instances[-1].writes,[b"ver\r",b"get alert.hashtag\r"])
        finally:
            connection.close()

    def test_configure_private_and_verify_before_send(self):
        key="ab"*16
        cfg, secret, apply=usb_protocol.validate_usb_selection(
            {**BASE,"psk":key,"apply_channel":True},"private")
        connection=usb_transport.UsbConnection(cfg)
        try:
            connection.configure(cfg,secret,apply)
            connection.send("alert test Hello")
            writes=FakePort.instances[-1].writes
            self.assertEqual(sum(x.startswith(b"set alert.psk ") for x in writes),1)
            self.assertEqual(FakePort.hashtag,"(unset)")
            self.assertEqual(FakePort.psk,key.upper())
            self.assertEqual(writes[-3:],[b"get alert.hashtag\r",b"get alert.psk\r",b"alert test Hello\r"])
        finally:
            connection.close()

    def test_private_verification_only_no_write_on_mismatch(self):
        cfg, secret, apply=usb_protocol.validate_usb_selection(
            {**BASE,"psk":"ab"*16,"apply_channel":False},"private")
        with self.assertRaises(TransportError):
            usb_transport.configure_usb(cfg,secret,apply)
        self.assertFalse(any(x.startswith(b"set ") for x in FakePort.instances[-1].writes))

    def test_existing_correct_private_no_reconfiguration(self):
        key="ab"*16
        FakePort.hashtag="(unset)"
        FakePort.psk=key.upper()
        cfg, secret, apply=usb_protocol.validate_usb_selection(
            {**BASE,"psk":key,"apply_channel":True},"private")
        usb_transport.configure_usb(cfg,secret,apply)
        self.assertFalse(any(x.startswith(b"set ") for x in FakePort.instances[-1].writes))

    def test_private_key_changed_blocks_send(self):
        FakePort.hashtag="(unset)"
        FakePort.psk="cd"*16
        cfg, _, _=usb_protocol.validate_usb_selection({**BASE,"psk":"ab"*16},"private")
        with self.assertRaises(TransportError):
            usb_transport.publish_usb(cfg,"alert test Must not send")
        self.assertFalse(any(x.startswith(b"alert test ") for x in FakePort.instances[-1].writes))

    def test_configure_hashtag_from_private(self):
        FakePort.hashtag="(unset)"
        cfg, secret, apply=usb_protocol.validate_usb_selection(
            {**BASE,"usb_channel":"#new-alerts","apply_channel":True},"hashtag")
        usb_transport.configure_usb(cfg,secret,apply)
        self.assertEqual(FakePort.hashtag,"new-alerts")
        self.assertIn(b"set alert.hashtag new-alerts\r",FakePort.instances[-1].writes)

    def test_config_write_ack_lost_verifies_without_replay(self):
        FakePort.omit_config_ack=True
        cfg, secret, apply=usb_protocol.validate_usb_selection(
            {**BASE,"psk":"ab"*16,"apply_channel":True},"private")
        with patch.object(usb_transport,"REPLY_TIMEOUT",.005):
            usb_transport.configure_usb(cfg,secret,apply)
        self.assertEqual(sum(x.startswith(b"set alert.psk ") for x in FakePort.instances[-1].writes),1)
