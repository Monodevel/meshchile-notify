# MeshChile Notify

Integración personalizada de Home Assistant para enviar notificaciones a la red MeshCore mediante el firmware Repeater Observer y el protocolo MeshChan.

**Versión: 1.2.0.** Elige uno de estos transportes:

- **USB directo:** funciona sin Internet, mediante la consola del firmware Observer y su función de alertas.
- **MQTT/TLS:** publica mensajes MeshChan v1 en los canales autorizados de un broker remoto o local.

## Instalación mediante HACS

1. En Home Assistant, abre **HACS**.
2. En el menú de tres puntos, selecciona **Repositorios personalizados**.
3. Introduce `https://github.com/Monodevel/meshchile-notify` y selecciona **Integración**.
4. Agrega el repositorio y descarga **MeshChile Notify**.
5. Reinicia Home Assistant.
6. Entra en **Ajustes → Dispositivos y servicios → Añadir integración → MeshChile Notify**.
7. Selecciona USB directo o MQTT.

El código estará disponible en la rama principal. Home Assistant 2025.2 o posterior es la compatibilidad objetivo, pendiente de validación integrada. La primera instalación puede requerir Internet para obtener las dependencias.

## Modo USB

Requiere un nodo con firmware MeshCore Observer compatible con `alert test <mensaje>` y puerto USB accesible para Home Assistant. Cierra picocom u otros clientes serial antes de configurar la integración.

En Home Assistant selecciona **USB directo**, luego **Canal hashtag (#)** o **Canal privado (PSK)**. El firmware dispone de un único canal de alertas; cambiar el tipo sustituye el destino anterior. No se podrá seleccionar otro canal USB para cada mensaje.

| Parámetro | Ejemplo |
|---|---|
| Puerto serial | /dev/ttyUSB0 o /dev/serial/by-id/... |
| Nombre del canal | ha-alertas |
| Tipo | Hashtag o privado |
| Configurar el canal en el Heltec | Activar solo si quieres cambiar la configuración de la radio |
| Máximo inicial | 100 bytes UTF-8 |

- **Hashtag:** introduce el nombre con o sin `#` y agrega el mismo hashtag en el receptor. No es confidencial. El firmware rechaza ciertos canales generales.
- **Privado:** genera una clave de 128 bits mediante `openssl rand -hex 16`, introduce sus 32 caracteres hexadecimales en el campo enmascarado y configura la misma clave en el receptor. El nombre del canal es una etiqueta local. La integración solo conserva la huella SHA-256 de la clave en el registro de configuración de HA; lee la configuración por USB para comprobarla y no registra el secreto.
- Si activas **Configurar el canal en el Heltec**, la integración ejecuta el comando de configuración correspondiente únicamente si el destino difiere. Si lo dejas desactivado, solo verifica la configuración existente. En ninguno de los dos casos modifica el estado de las alertas automáticas ni transmite un mensaje de prueba al guardar.
- Si una reconfiguración falla después de intentar modificar el canal, los envíos anteriores se suspenden hasta reconfigurar o recargar la integración, para no enviar al destino equivocado.

La velocidad es 115200, 8N1. Usa la ruta persistente del dispositivo cuando esté disponible. El proceso de Home Assistant necesita permisos de lectura y escritura sobre el puerto. El modo USB funciona sin MQTT ni Internet una vez instalado. La radio, el servidor y el equipo de red que requiera la automatización deben seguir alimentados.

Ejemplo de acción:

```yaml
action: meshchile_notify.send_message
data:
  channel: ha-alertas
  message: "Prueba de notificacion USB"
```

Se crea una entidad nativa de notificación para el canal configurado; comprueba el identificador real en Home Assistant:

```yaml
action: notify.send_message
target:
  entity_id: notify.meshchile_ha_alertas
data:
  message: "Prueba de notificacion"
```

### Límites del firmware

- USB usa un solo canal de alertas preconfigurado en la radio, no puede cambiar de canal por mensaje.
- El firmware añade el prefijo `[test]` al mensaje.
- La configuración USB verifica el hashtag o la huella de la PSK antes de cada notificación. El firmware puede devolver la PSK por la consola USB; la integración la procesa localmente para calcular su huella, sin guardarla en texto plano ni mostrarla en registros. La respuesta exacta de la consola debe verificarse en la versión física del firmware.
- Los hashtags tienen una clave derivada del nombre; no son adecuados para información sensible.
- El límite inicial es 100 bytes (configurable hasta 120); los textos demasiado largos se rechazan sin truncar.
- Algunos adaptadores CP210x reinician el ESP32 al abrir el puerto. El inicio de la integración espera hasta 24 segundos para detectar la consola y conserva el puerto abierto entre notificaciones. Si se pierde la conexión, la siguiente acción puede intentar abrirla de nuevo. Una transmisión no confirmada no se reintenta automáticamente, ya que pudo haber sido enviada. Una respuesta positiva de la consola no confirma recepción por otro nodo.

## Modo MQTT

Alternativamente selecciona MQTT y configura un broker autorizado, el puerto TLS, prefijo, canales, usuario, contraseña, remitente e identificador de isla. Los nombres de canal distinguen mayúsculas y minúsculas.

Valores iniciales para MeshChile: `bridge-msc.meshchile.cl:8884`, prefijo `meshchan/CL`, canal de ejemplo `bots`. Debe disponerse de acceso autorizado al broker y conocer la configuración real de la red.

```yaml
action: meshchile_notify.send_message
data:
  channel: bots
  message: "Prueba MQTT"
```

Cada envío usa MQTT QoS 1 sin retención y validación TLS de certificado y hostname. Las credenciales se configuran en Home Assistant; no se incluyen en el repositorio. El ACK de MQTT no confirma la recepción por LoRa.

## Seguridad y validación

- Serializa el tráfico para reducir posibles descartes (mínimo 3 segundos entre intentos, hasta 10 intentos/minuto).
- Solo permite el comando de alerta validado en modo USB; bloquea caracteres de control y saltos de línea.
- No hay almacenamiento persistente, retransmisión automática ni conmutación entre transportes.
- No sustituye a un sistema de alarma certificado.
- 38 pruebas unitarias: `python -m unittest discover -s tests -v`. Estas pruebas usan conexiones simuladas; es necesario validar la instalación completa dentro de tu instancia de Home Assistant y confirmar recepción real con el dispositivo MeshCore.

Documentación técnica: [MeshCore Observer Fault Alerts](https://observer.gessaman.com/docs.html?doc=ALERTS.md), [Home Assistant Notify Entity](https://developers.home-assistant.io/docs/core/entity/notify/) y [HACS](https://hacs.dev/docs/faq/custom_repositories/).
