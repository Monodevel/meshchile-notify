"""Test transport orchestration with a mock Paho client, not a network broker."""
import importlib.util
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import patch

path = Path(__file__).resolve().parents[1] / "custom_components/meshchile_notify/transport.py"
paho = ModuleType("paho")
mqtt_pkg = ModuleType("paho.mqtt")
mqtt = ModuleType("paho.mqtt.client")
mqtt.MQTTv311 = 4
mqtt.MQTT_ERR_SUCCESS = 0
mqtt.CallbackAPIVersion = SimpleNamespace(VERSION2=2)
paho.mqtt = mqtt_pkg
mqtt_pkg.client = mqtt

CONFIG = {"host":"broker.invalid","port":8884,"username":"u","password":"p",
          "origin_bridge":"a"*64}

class FakeClient:
    reject = False
    reject_publish = False
    instances = []
    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.disconnected = False
        self.connected = False
        self.info = None
        self.sent = None
        self.instances.append(self)
    def username_pw_set(self, username, password):
        self.auth = (username, password)
    def tls_set_context(self, context):
        self.context = context
    def connect(self, host, port, keepalive):
        self.addr = (host, port)
        return 0
    def loop(self, timeout):
        if not self.connected:
            self.connected = True
            self.on_connect(self,None,None,SimpleNamespace(
                is_failure=self.reject, value=135 if self.reject else 0),None)
        elif self.info:
            self.info.ack = True
        return 0
    def publish(self, topic, payload, qos, retain):
        self.sent = (topic,payload,qos,retain)
        class Info:
            ack = False
            def is_published(self):
                return self.ack
        self.info = Info()
        self.info.rc = 4 if self.reject_publish else 0
        return self.info
    def disconnect(self):
        self.disconnected = True
mqtt.Client = FakeClient

with patch.dict(sys.modules, {"paho":paho, "paho.mqtt":mqtt_pkg, "paho.mqtt.client":mqtt}):
    spec = importlib.util.spec_from_file_location("meshchan_transport", path)
    transport = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(transport)

class TestTransport(unittest.TestCase):
    def setUp(self):
        FakeClient.reject = False
        FakeClient.reject_publish = False
        FakeClient.instances.clear()
    def test_verify_connection_no_publish(self):
        transport.check_connection(CONFIG)
        c = FakeClient.instances[-1]
        self.assertIsNone(c.sent)
        self.assertTrue(c.disconnected)
        self.assertTrue(c.context.check_hostname)
        self.assertEqual(c.addr, ("broker.invalid",8884))
    def test_ack_and_no_retention(self):
        transport.publish_message(CONFIG,"meshchan/CL/bots","{}")
        c=FakeClient.instances[-1]
        self.assertEqual(c.sent, ("meshchan/CL/bots","{}",1,False))
        self.assertTrue(c.info.ack)
        self.assertTrue(c.disconnected)
    def test_auth_rejected(self):
        FakeClient.reject = True
        with self.assertRaises(transport.AuthError):
            transport.check_connection(CONFIG)
        self.assertTrue(FakeClient.instances[-1].disconnected)
    def test_fail_publish(self):
        FakeClient.reject_publish = True
        with self.assertRaises(transport.TransportError):
            transport.publish_message(CONFIG,"meshchan/CL/bots","{}")
        self.assertTrue(FakeClient.instances[-1].disconnected)
        self.assertEqual(len(FakeClient.instances),1)
    def test_ack_deadline(self):
        with patch.object(transport, "ACK_TIMEOUT", 0):
            with self.assertRaises(transport.TransportError):
                transport.publish_message(CONFIG,"meshchan/CL/bots","{}")
        self.assertEqual(len(FakeClient.instances),1)
        self.assertTrue(FakeClient.instances[-1].disconnected)
