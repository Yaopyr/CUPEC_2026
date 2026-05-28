import asyncio
import threading
import time
from typing import Optional

from bleak import BleakScanner, BleakClient

from PyQt6.QtCore import QObject

from app.communication.base import BaseComm, CommunicationError
from app.utils.logger import logger

SERVICE_UUID = "4fafc201-1fb5-459e-8fcc-c5c9c331914b"
CHAR_UUID = "beb5483e-36e1-4688-b7f5-ea07361b26a8"
DEVICE_NAME = "CUPEC-TMR-Meter"


class BLEComm(BaseComm):
    SCAN_TIMEOUT_S = 8.0
    RECONNECT_DELAY_S = 2.0

    def __init__(self, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._client: Optional[BleakClient] = None
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._thread: Optional[threading.Thread] = None
        self._running: bool = False
        self._address: str = ""
        self._reconnect: bool = False

    def connect(self, **kwargs) -> None:
        address = kwargs.get("address", "")
        if not address:
            raise CommunicationError("No BLE device address specified")
        self._address = address
        self._running = True
        self._reconnect = True

        self._loop = asyncio.new_event_loop()
        self._thread = threading.Thread(target=self._run_loop, daemon=True)
        self._thread.start()

    def _run_loop(self) -> None:
        asyncio.set_event_loop(self._loop)
        self._loop.run_until_complete(self._connect_and_listen())

    async def _connect_and_listen(self) -> None:
        while self._running and self._reconnect:
            try:
                self._client = BleakClient(self._address, disconnected_callback=self._on_disconnected)
                await self._client.connect()
                logger.info(f"BLE connected: {self._address}")

                await self._client.start_notify(CHAR_UUID, self._on_data_received)
                self._set_connected(True)

                while self._running and self._client and self._client.is_connected:
                    await asyncio.sleep(0.1)

            except Exception as e:
                logger.error(f"BLE connection failed: {e}")
                self.error_occurred.emit(f"蓝牙连接失败: {e}")
                self._set_connected(False)
                if self._running and self._reconnect:
                    await asyncio.sleep(self.RECONNECT_DELAY_S)

    def _on_data_received(self, _sender, data: bytearray) -> None:
        try:
            text = data.decode("utf-8", errors="replace")
            for line in text.splitlines():
                line = line.strip()
                if line:
                    self.data_received.emit(line)
        except Exception as e:
            logger.error(f"BLE data decode error: {e}")

    def _on_disconnected(self, _client) -> None:
        logger.warning("BLE disconnected")
        self._set_connected(False)
        self.error_occurred.emit("蓝牙连接已断开")

    def disconnect(self) -> None:
        self._running = False
        self._reconnect = False
        try:
            if self._loop and self._client:
                asyncio.run_coroutine_threadsafe(self._disconnect_client(), self._loop)
        except Exception:
            pass
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=3.0)
        self._set_connected(False)
        logger.info("BLE disconnected by user")

    async def _disconnect_client(self) -> None:
        if self._client and self._client.is_connected:
            try:
                await self._client.stop_notify(CHAR_UUID)
                await self._client.disconnect()
            except Exception:
                pass

    def send(self, data: str) -> None:
        if not self._client or not self._client.is_connected:
            raise CommunicationError("BLE not connected")
        try:
            payload = (data + "\n").encode("utf-8")
            future = asyncio.run_coroutine_threadsafe(
                self._client.write_gatt_char(CHAR_UUID, payload, response=False),
                self._loop,
            )
            future.result(timeout=2.0)
            logger.debug(f"BLE sent: {data}")
        except Exception as e:
            logger.error(f"BLE send failed: {e}")
            raise CommunicationError(f"发送失败: {e}")

    @staticmethod
    def list_devices() -> list[dict]:
        results: list[dict] = []

        async def scan():
            devices = await BleakScanner.discover(timeout=BLEComm.SCAN_TIMEOUT_S)
            for d in devices:
                name = d.name or d.address
                if d.name and DEVICE_NAME.lower() in d.name.lower():
                    results.insert(0, {"name": name, "address": d.address})
                else:
                    results.append({"name": name, "address": d.address})

        try:
            asyncio.run(scan())
        except Exception as e:
            logger.error(f"BLE scan failed: {e}")
        return results
