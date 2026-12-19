# Mpy-BLOX
MicroPython building blox for ESP32-based devices.
This framework is a hobby project intended to make my life easier when working
on IoT MicroPython projects with the ESP32 microcontroller, mostly for home automation.

The framework can be used in two ways:
* Library only: Use the library or parts of it with your own `main.py`.
* App managed: The Mpy-BLOX framework provides it's own `main.py` and starts an asyncio loop.
User entrypoint will be expected in module `user_main` as `async def user_main()`.

*This project should not be considered production quality. Use at your own risk.*

## Configuration
There's 2 config locations, the main config is loaded from `settings.json`.
There is also a secured configuration that should be provisioned once.
This, for now, can only be done using an auto-deleted `provision.json`.
The secured configuration is stored insude of ESP32-NVS, *weakly* encrypted with the *device ID*.

In the examples a sample `settings.json` and `provision.json` is provided.

## MQTT OTA update channel
The framework can update it's MicroPython-based code over MQTT, listening for an update list over a channel topic.
When instructed, or automatically, it is then able to subscribe to receive the update files over the MQTT connection.
The updates over this update channel are much faster than over the USB-serial connection.

Two types of updates are supported:
* `wheel`: Micropython wheel packages, most likely the library package of this framework. :)
* `src`: Various source files, indicated by a path. Use this to update user_main or settings remotely.

In the examples a sample of the JSON payload on the update channel is provided in `update-channel.json`.
The framework expects this in topic `mpypi/channels/{update.channel}` where `update.channel` is sourced from settings.

The update files themselves need to be send as binaries to topic:
`mypypi/packages/{pkg_type}/{pkg_path?}/{pkg_sha256}` where `pkg_type` is either `wheel` or `src`.
For type `src` add the `pkg_path`.

## MQTT OTA update script
To command a remote device to update with the latest version using MQTT a script is provided:

`poetry run python scripts/publish_ota_update.py --device-ids esp32-840d8ed29760 --dev`

The flag `--dev` adds a dev-flag to the version number.

You can update additional src files using `--extra-src-files SRC_FILE`, ideal for things like
the device specific `settings.json` and `user_main.py`

This is currently the fastest way of updating, even during development since serial can be quite
slow. However, serial is more reliable especially in the case the nework or MQTT is broken... ;)

## Makefile instructions
The Makefile provides a simple interface to install and provision a device with the Mpy-BLOX framework.

### Requirements
The buildsystem uses the default MicroPython tool *mpremote* to communicate with your board.

* This project assumes micropython **v1.22** source level and **mpy6** bytecode version!
* Currently library 'zlib' is required to be installed or available as a frozen module.
* When using **WSL2 on Windows**: the win32 version of *mpremote* is required, because of 
missing direct serial communication on WSL2. There may be limitations but seems to work well through /mnt.
* Micropython CLI-utilities, including *mpremote* and *mpy-cross*.
* For MQTT OTA updates: mqttx-cli 

### Device selection
The Make variable `DEVICE` allows you to set the device to connect to, otherwise the first device found is used.
Be sure to set `DEVICE` when having multiple (serial) devices connected, e.g.: `make DEVICE=COM4 repl`.

### Install lib/app framework
* deploy-lib: Installs the mpy_blox library to /lib to use Mpy-BLOX as as library-only framework.
* deploy-app: Installs main.py, settings file and provisioning for the full Mpy-BLOX managed app framework.

### Remove lib framework
* unprovision: Clears secure config part.
* purge-lib: Removes all /lib libraries.

### Misc
* repl: Open a REPL
* mounted-repl: Open a REPL with the current directory mounted as a remote filesystem.

## UNIX platform
Limited support for the UNIX micropython port is available. Most modules will >not< be available,
e.g. anything to do with hardware and without the full managed app mode!
The MQTT client and the hardware-independent Home Assistant discoverable modules are available,
including `MQTTSwitch` — pass `pin_id=None` to get a software-only switch. OTA updates
(`mqtt/update.py`) are ESP32-only.

### MQTT events and Last Will
Apps can publish named, unretained events under a base topic with
`mqtt.event.MQTTEventPublisher`:

```python
from mpy_blox.mqtt import MQTTConnectionManager
from mpy_blox.mqtt.event import MQTTEventPublisher

mqtt_conn = MQTTConnectionManager.get_connection()
await mqtt_conn.connect()
events = MQTTEventPublisher(mqtt_conn, 'turntable')
await events.fire('needle_drop', {'ts': 1767580800})  # -> turntable/needle_drop
```

The MQTT client also supports a Last Will: add a `will` dict to the `mqtt` config
(e.g. `{"topic": "turntable/status", "payload": "offline", "retain": true}`) and the
broker publishes it if the device disconnects ungracefully.

### MQTT reconnection

The client automatically detects connection loss (via keepalive pings, default
60s — override with `keep_alive_interval` in the `mqtt` config) and reconnects
with exponential backoff (1s → 60s cap). On reconnect it re-subscribes all
topics and fires registered callbacks so apps can re-publish retained state:

```python
async def republish_status():
    await mqtt_conn.publish(MQTTMessage('mydevice/status', 'online', retain=True))

mqtt_conn.add_on_connect(republish_status)
```

Publishes during downtime are dropped with a warning (QoS 0 semantics).
`add_on_disconnect(callback)` fires when the connection is lost.

### Build instructions
Use `make dist-unix` to create a wheel file for the UNIX-platform. By default, this will create a
wheel for the x64-architecture! You can specify the platform manually using `UNIX_MARCH` with one
of the options crom `mpy-cross` in case you need it for another platform,
for example: `make UNIX_MARCH=armv6 dist-unix`

### UNIX specific features: asyncio subprocess support
To facilitate scripting and run other command line applications, a `async_process.AsyncProcess`
class/module is provided akin to CPython's 'subprocess' for micropython.

The class allows you to run and manage applications using a context interface and asyncio streams:

```python
from mpy_blox.unix.async_process import AsyncProcess

async def user_main():
    async with AsyncProcess('bash', '-c', 'echo "line 1"; sleep 1; echo "line 2"; sleep 1; echo "line 3"',
                      stdout=True, stderr=False) as p:
        while p.running:
            line = await p.stdout.read()
            if not line:
                break
            print(line.decode())

        exit_code = await p.close()
        print(f"Exit code: {exit_code}")
```

### Deploying UNIX app
There is a very limited UNIX deployment available using make target `deploy-unix`. To make use
of it be sure to create an empty folder you want to use as the containment, it will only work
with an empty folder for the initial setup. Connection credentials need to be provided through
an active ssh-agent with pubkey support, provide the connection details using `UNIX_SFTP_DESTINATION`.

The `deploy-unix` target will populate the folder with the lib and your `settings.json` and
`user_main.py`:

```console
$ make UNIX_SFTP_DESTINATION="root@10.10.0.2:micropython" UNIX_MARCH=armv6 deploy-unix
...
$ ssh root@10.10.0.2                                                                  
...
root@OpenWrt:~# cd micropython/
root@OpenWrt:~/micropython# micropython unix_main.py 
INFO:system:VFS state /: 12115.968/23719.936, free 11603.968 (kB), blocksize 4096
INFO:system:Memory heap state: 14.832/1024.528, free 1009.696 (kB)
INFO:system:Mpy-BLOX: Limited UNIX Core succesfully loaded
INFO:root:Hello from user_main :)
root@OpenWrt:~/micropython# 
```

After the initial setup best to just manually update your files, unless you want to purge
the folder each time. But this helps you get started.
