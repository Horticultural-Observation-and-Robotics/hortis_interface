"""
A fake kiichigo controller for tests: a serial-like transport that speaks the real wire
protocol (kiichigo.protocol), so the motion plugin is tested through the genuine
kiichigo.Controller.

It is deliberately simple: setpoints are applied instantly (no velocity limits), homing takes
0.2 s and ends at 0, limit switches don't exist. For realistic dynamics use the C++ simulator
shipped with kiichigoFirmware (tests/sim_server.cpp), which exposes a /dev/pts port.

    transport = FakeController()
    ctl = kiichigo.Controller(transport=transport)
"""

from __future__ import annotations

import struct
import threading
import time

from kiichigo import protocol as P

JOINTS = [("x", 0.0, 1200.0, 100.0, 300.0), ("y", 0.0, 600.0, 100.0, 300.0), ("z", 0.0, 320.0, 5.0, 25.0)]


class FakeController:
    def __init__(self, status_period: float = 0.02):
        self.status_period = status_period
        self.decoder = P.FrameDecoder()
        self.out = bytearray()
        self.lock = threading.Lock()
        self.t0 = time.monotonic()
        self.next_status = 0.0
        self.state = P.State.DISABLED
        self.alarm = P.AlarmCode.NONE
        self.enabled = False
        self.homed = 0
        self.pos = [50.0, 50.0, 10.0]
        self.last_seq = 0
        self.homing_until = None
        self.last_setpoint = 0.0
        self.closed = False
        self.commands = []

    # ------------------------------------------------------------- serial-like API
    def write(self, data: bytes) -> int:
        for payload in self.decoder.feed(bytes(data)):
            self._handle(payload)
        return len(data)

    def read(self, n: int) -> bytes:
        if self.closed:
            raise OSError("closed")
        time.sleep(0.002)
        self._tick()
        with self.lock:
            chunk, self.out[:] = bytes(self.out[:n]), self.out[n:]
        return chunk

    def close(self) -> None:
        self.closed = True

    def reset_input_buffer(self) -> None:
        pass

    # ------------------------------------------------------------- controller model
    def _send(self, payload: bytes) -> None:
        with self.lock:
            self.out += P.encode_frame(payload)

    def _ack(self, cmd: int, result=P.Result.OK) -> None:
        self._send(struct.pack("<BBB", P.Msg.ACK, cmd, int(result)))

    def _event(self, code, joint=P.NO_JOINT, value=0.0) -> None:
        self._send(struct.pack("<BBBf", P.Msg.EVENT, int(code), joint, value))

    def _tick(self) -> None:
        now = time.monotonic()
        if self.homing_until and now >= self.homing_until:
            self.homing_until = None
            self.pos = [0.0, 0.0, 0.0]
            self.homed = 0b111
            self.state = P.State.IDLE
            self._event(P.EventCode.HOMING_COMPLETE)
        if self.state == P.State.RUNNING and now - self.last_setpoint > 0.1:
            self.state = P.State.IDLE                    # drained / watchdog
        if now >= self.next_status:
            self.next_status = now + self.status_period
            n = len(JOINTS)
            body = struct.pack("<IBBHHBBBBBB", int((now - self.t0) * 1e6) & 0xFFFFFFFF, int(self.state),
                               int(self.alarm), 0, self.last_seq, 0, int(self.enabled), self.homed, 0, 0, n)
            vals = []
            for p in self.pos:
                vals += [p, 0.0]
            self._send(bytes([P.Msg.STATUS]) + body + struct.pack(f"<{2 * n}f", *vals))

    def _handle(self, payload: bytes) -> None:
        mid = payload[0]
        self.commands.append(P.Msg(mid).name if mid in P.Msg._value2member_map_ else mid)
        if mid == P.Msg.GET_INFO:
            body = struct.pack("<BBBBIIII", P.PROTOCOL_VERSION, len(JOINTS), 32, 3, 10000, 1000, 20000, 100000)
            for name, lo, hi, v, a in JOINTS:
                flags = P.JointFlag.CAN_HOME | P.JointFlag.HAS_MIN_SWITCH
                body += bytes([len(name)]) + name.encode() + struct.pack("<Bfffff", int(flags), lo, hi, v, a, 5.0)
            self._send(bytes([P.Msg.INFO]) + body)
        elif mid == P.Msg.PING:
            self._send(bytes([P.Msg.PONG]) + payload[1:5])
        elif mid == P.Msg.ENABLE:
            on = bool(payload[1])
            if not on and self.state in (P.State.RUNNING, P.State.HOMING):
                return self._ack(mid, P.Result.BAD_STATE)
            self.enabled = on
            self.state = P.State.IDLE if on else P.State.DISABLED
            if not on:
                self.homed = 0
            self._ack(mid)
        elif mid == P.Msg.HOME:
            if self.state != P.State.IDLE:
                return self._ack(mid, P.Result.BAD_STATE)
            self.state = P.State.HOMING
            self.homing_until = time.monotonic() + 0.2
            self._ack(mid)
        elif mid == P.Msg.SETPOINT:
            if self.state == P.State.ALARM or not self.enabled:
                return
            seq = struct.unpack_from("<H", payload, 1)[0]
            vals = struct.unpack_from(f"<{len(JOINTS)}f", payload, 3)
            self.pos = list(vals)
            self.last_seq = seq
            self.last_setpoint = time.monotonic()
            self.state = P.State.RUNNING
        elif mid == P.Msg.STOP:
            if self.state == P.State.RUNNING:
                self.state = P.State.IDLE
            self._ack(mid)
        elif mid == P.Msg.ESTOP:
            self.state, self.alarm = P.State.ALARM, P.AlarmCode.ESTOP
            self._ack(mid)
            self._event(P.EventCode.ALARM_RAISED, value=float(P.AlarmCode.ESTOP))
        elif mid == P.Msg.CLEAR_ALARM:
            self.state, self.alarm = (P.State.IDLE if self.enabled else P.State.DISABLED), P.AlarmCode.NONE
            self._ack(mid)
        elif mid == P.Msg.SET_POSITION:
            mask = payload[1]
            vals = struct.unpack_from(f"<{len(JOINTS)}f", payload, 2)
            for i in range(len(JOINTS)):
                if mask >> i & 1:
                    self.pos[i] = vals[i]
                    self.homed |= 1 << i
            self._ack(mid)
        else:
            self._ack(mid)
