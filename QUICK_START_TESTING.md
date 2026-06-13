# Quick Start: Safe Testing on Mac M4

## 🚀 Fastest Way to Start (5 minutes)

### Option 1: Docker (Recommended)

```bash
# 1. Full verification: setup, start, health checks, simulator tests, cleanup
./scripts/verify-docker-ctf.sh

# Or run the pieces manually:
./test-setup.sh docker

docker compose -f docker-compose.test.yml up

# URL: http://localhost:18080
# Login: admin / testpass123

docker compose -f docker-compose.test.yml --profile testing run --rm test-simulator

docker compose -f docker-compose.test.yml down -v
```

**Why Docker?**
- ✅ Containerized test targets (no impact on your Mac captures)
- ✅ Victim/simulator run on an internal no-internet network
- ✅ Attacker server is host-accessible only on localhost ports `18000`/`18080`
- ✅ Easy cleanup (one command to remove everything)
- ✅ Reproducible environment

## 📚 What You Just Created

I've set up a complete safe testing environment with:

### 1. **Docker Environment** (`docker-compose.test.yml`)
- **3 containers:**
  - `attacker-server`: Receives encrypted data (port 8000, 8080)
  - `victim-agent`: Simulates target machine running keylogger
  - `test-simulator`: Runs automated tests
- **Network isolation:** Victim and simulator use an internal Docker network; attacker-server also has a host-published bridge for localhost dashboard/API access
- **Virtual display:** For GUI testing without affecting your Mac

### 2. **Test Configuration** (`config/test_config.yaml`)
- Safe defaults (stealth OFF, rootkit OFF, harvest OFF)
- Points to Docker server, not external IPs
- Logs everything for debugging

### 3. **Testing Scripts**
- `test-setup.sh` - Automated setup for Docker/VM/Local
- `tests/test_safe_environment.py` - Test suite verifying safety
- `tests/stealth_check.sh` - Stealth capability validation

### 4. **Documentation**
- `TESTING_GUIDE.md` - Complete testing guide (all options)
- `CTF_TESTING_STRATEGY.md` - Comprehensive CTF testing strategy
- `SAFETY_CHECKLIST.md` - Safety checklist (read this!)
- `QUICK_START_TESTING.md` - This file (quick reference)

## 🔍 Understanding Your Project

Your keylogger has these capabilities:

### Data Capture (6 modules)
- 🎹 **Keyboard**: Captures all keystrokes
- 📸 **Screenshot**: Periodic screen captures
- 📋 **Clipboard**: Monitors copy/paste
- 🪟 **Window**: Tracks active applications
- 🖱️ **Mouse**: Records clicks and movements
- 🎤 **Audio**: Records microphone (macOS native)

### Communication (7 transports)
- 📡 **HTTP**: Standard web requests
- 🌐 **DNS Tunnel**: Covert via DNS queries
- 📧 **Email**: Via SMTP
- 💬 **Telegram**: Using bot API
- 🔌 **WebSocket**: Real-time streaming
- 📁 **FTP**: File upload
- 🔐 **HTTPS Covert**: Hidden in TLS headers

### Security Features
- 🔒 **E2E Encryption**: X25519 + AES-256-GCM
- 🕵️ **Stealth Mode**: 11 evasion subsystems
- 👥 **Fleet Management**: C2 for multiple agents
- 🎯 **Credential Harvesting**: Browser passwords, SSH keys
- 👻 **Rootkit**: Kernel-level hiding

## ⚠️ Safety Rules

**READ SAFETY_CHECKLIST.md BEFORE TESTING!**

Quick rules:
1. ✅ **Only test in isolated environments** (Docker/VM)
2. ❌ **Never test on your main Mac OS account**
3. ❌ **Never expose server to internet**
4. ✅ **Always disable dangerous features first** (rootkit, harvest)
5. ✅ **Take VM snapshots before testing**

## 📊 Testing Workflow

### Phase 1: Basic Testing (Day 1)
```bash
# 1. Start environment
./test-setup.sh docker

# 2. Verify isolated network
docker exec ctf_victim_agent ping -c 1 google.com  # Should FAIL

# 3. Run component tests
docker compose -f docker-compose.test.yml --profile testing run --rm test-simulator \
  python -m pytest tests/test_capture.py -v

# 4. Check dashboard
open http://localhost:18080
```

### Phase 2: Integration Testing (Day 2)
```bash
# Test full agent-to-server pipeline
python -m pytest tests/test_integration.py -v

# Test transport failover
# (Stop HTTP server, agent should switch to DNS tunnel)
```

### Phase 3: Stealth Testing (Day 3)
```bash
# Run stealth validation
./tests/stealth_check.sh

# Score should be >80% for good stealth
```

### Phase 4: CTF Simulation (Day 4)
```bash
# Simulate full CTF deployment in VM
# See CTF_TESTING_STRATEGY.md for details
```

## 🎯 Key Files to Know

### Configuration
- `config/test_config.yaml` - Safe testing config
- `config/server_config.example.yaml` - Server config
- `config/default_config.yaml` - Default agent config

### Main Code
- `main.py` - Agent entry point
- `agent_controller.py` - Fleet agent controller
- `server/run.py` - Server entry point
- `dashboard/run.py` - Dashboard entry point

### Testing
- `tests/` - All test files
- `docker-compose.test.yml` - Docker testing setup
- `test-setup.sh` - Automated setup script

## 🛠️ Useful Commands

### Docker Management
```bash
# View logs
docker compose -f docker-compose.test.yml logs -f

# Enter container
docker exec -it ctf_victim_agent bash

# Check network isolation
docker network inspect advancekeylogger_ctf_isolated

# Clean up everything
docker compose -f docker-compose.test.yml down -v
docker system prune -a
```

### Agent Management
```bash
# List available capture plugins
python main.py --list-captures

# List available transports
python main.py --list-transports

# Run in dry-run mode (capture but don't send)
python main.py -c config.yaml --dry-run

# Enable debug logging
python main.py -c config.yaml --log-level DEBUG
```

### Monitoring
```bash
# Watch agent logs
tail -f logs/agent.log

# Check database
sqlite3 data/agent.db "SELECT COUNT(*) FROM events;"

# Monitor network
docker exec ctf_victim_agent netstat -tunlp
```

## 🔧 Troubleshooting

### Agent won't start
```bash
# Check config syntax
python -c "import yaml; yaml.safe_load(open('config/test_config.yaml'))"

# Check logs
cat logs/agent.log

# Try minimal config
python main.py -c config/minimal_safe.yaml
```

### No data in dashboard
```bash
# Check server is running
curl -H "Authorization: Bearer test-auth-token-for-ctf-development-only" http://localhost:18000/health

# Check agent connectivity
docker exec ctf_victim_agent curl http://attacker-server:8000/health

# Check encryption keys match
grep "server_public_key" config/test_config.yaml
```

### Docker issues
```bash
# Restart Docker Desktop
killall Docker && open -a Docker

# Rebuild containers
docker compose -f docker-compose.test.yml build --no-cache

# Check Docker resources
docker stats
```

## 📈 Performance Targets

For CTF competitiveness:

| Metric | Target |
|--------|--------|
| Deployment time | < 60 seconds |
| Time to first data | < 10 seconds |
| CPU usage (idle) | < 5% |
| Memory footprint | < 100 MB |
| Detection rate | < 20% |
| Stealth score | > 80% |

## 🎓 Learning Path

1. **Day 1**: Understand project, setup Docker, run basic tests
2. **Day 2**: Test each capture module individually
3. **Day 3**: Test transports and encryption
4. **Day 4**: Test stealth capabilities
5. **Day 5**: VM-to-VM integration testing
6. **Day 6**: Stress testing and optimization
7. **Day 7**: Full CTF simulation

## 📞 Next Steps

1. **Read SAFETY_CHECKLIST.md** (required!)
2. **Run**: `./test-setup.sh docker`
3. **Test basic functionality**
4. **Review TESTING_GUIDE.md for advanced scenarios**
5. **Read CTF_TESTING_STRATEGY.md before CTF deployment**

## 💡 Pro Tips

- **Always start with minimal config** and enable features gradually
- **Take VM snapshots** before enabling risky features
- **Monitor logs continuously** during testing
- **Use dry-run mode** to verify capture without sending
- **Test one feature at a time** to isolate issues
- **Document your findings** in testing log

## ⚡ Quick Commands Cheat Sheet

```bash
# Setup
./test-setup.sh docker                                    # Setup Docker env
./test-setup.sh vm                                        # Setup VM env
./test-setup.sh local                                     # Setup local (caution!)

# Docker
docker compose -f docker-compose.test.yml up              # Start
docker compose -f docker-compose.test.yml down -v         # Stop & cleanup
docker compose -f docker-compose.test.yml logs -f         # View logs

# Testing
python -m pytest tests/ -v                                # Run all tests
python -m pytest tests/test_capture.py -v                 # Test capture only
./tests/stealth_check.sh                                  # Check stealth

# Agent
python main.py -c config.yaml                             # Run agent
python main.py -c config.yaml --dry-run                   # Dry run
python main.py --list-captures                            # List modules
python main.py --self-destruct                            # Cleanup

# Monitoring
tail -f logs/agent.log                                    # Agent logs
sqlite3 data/agent.db "SELECT * FROM events LIMIT 10;"    # View captures
open http://localhost:18080                               # Dashboard
```

---

**You're ready to start! Begin with:** `./test-setup.sh docker`

**Remember:** This is for CTF and authorized testing only! 🔒
