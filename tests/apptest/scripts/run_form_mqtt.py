from ui.flash import render_flash_notices
from ui.mqtt_connection import render_mqtt_connection_form, render_mqtt_status

render_flash_notices()

render_mqtt_connection_form(form_key="t_mqtt")
render_mqtt_status()
