#!/bin/bash
# Quick Setup Script for Safe CTF Testing Environment
# Usage: ./test-setup.sh [docker|vm|local]

set -e

RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m' # No Color

print_banner() {
    echo -e "${GREEN}"
    echo "=================================================="
    echo "  AdvanceKeyLogger - Safe Testing Setup"
    echo "  For CTF and Authorized Security Research Only"
    echo "=================================================="
    echo -e "${NC}"
}

print_warning() {
    echo -e "${YELLOW}⚠️  WARNING: $1${NC}"
}

print_error() {
    echo -e "${RED}❌ ERROR: $1${NC}"
}

print_success() {
    echo -e "${GREEN}✅ $1${NC}"
}

check_dependencies() {
    echo "Checking dependencies..."

    if ! command -v python3 &> /dev/null; then
        print_error "Python 3 not found. Install with: brew install python3"
        exit 1
    fi

    local python_version=$(python3 -c 'import sys; print(f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}")')
    if ! python3 - <<'PY'
import sys
raise SystemExit(0 if sys.version_info >= (3, 9) else 1)
PY
    then
        print_error "Python 3.9+ required. Current: $python_version"
        exit 1
    fi

    print_success "Python $python_version found"
}

setup_docker() {
    echo -e "\n${GREEN}Setting up Docker testing environment...${NC}\n"

    if ! command -v docker &> /dev/null; then
        print_error "Docker not found. Install with: brew install --cask docker"
        exit 1
    fi

    if ! docker info &> /dev/null; then
        print_error "Docker daemon not running. Start Docker Desktop and try again."
        exit 1
    fi

    print_success "Docker is available"

    # Generate server keys and sync the agent config public key.
    python3 -m venv venv 2>/dev/null || true
    source venv/bin/activate 2>/dev/null || true
    pip install -q pyyaml cryptography
    PYTHON=python3 ./scripts/prepare-docker-test-config.sh \
        config/server_config.test.yaml \
        config/test_config.yaml \
        config/test_config.generated.yaml \
        config/server_keys.yaml
    print_success "Generated Docker test config with server public key"

    echo -e "\nBuilding Docker images (this may take a few minutes)..."
    docker compose -f docker-compose.test.yml build

    print_success "Docker environment ready!"
    echo -e "\n${GREEN}To start testing:${NC}"
    echo "  1. Start environment: docker compose -f docker-compose.test.yml up"
    echo "  2. Open dashboard: http://localhost:18080 (admin/testpass123)"
    echo "  3. Run tests: docker compose -f docker-compose.test.yml --profile testing run --rm test-simulator"
    echo "  4. Stop: docker compose -f docker-compose.test.yml down -v"
}

setup_vm() {
    echo -e "\n${GREEN}Setting up VM testing environment...${NC}\n"

    if ! command -v utm &> /dev/null; then
        print_warning "UTM not found. Installing..."
        brew install --cask utm
    fi

    print_success "UTM is available"

    echo -e "\n${YELLOW}Manual VM Setup Required:${NC}"
    echo "1. Download Ubuntu ARM64 ISO:"
    echo "   https://cdimage.ubuntu.com/releases/22.04/release/"
    echo ""
    echo "2. Create two VMs in UTM:"
    echo "   - Attacker VM: 2GB RAM, 20GB disk"
    echo "   - Victim VM: 2GB RAM, 20GB disk"
    echo ""
    echo "3. Configure network:"
    echo "   - Create 'Host-Only' network adapter"
    echo "   - Attacker: 192.168.100.10"
    echo "   - Victim: 192.168.100.20"
    echo ""
    echo "4. Install on each VM:"
    echo "   sudo apt update && apt install -y python3.11 python3-pip git"
    echo ""
    echo "5. Follow instructions in TESTING_GUIDE.md"

    open "https://cdimage.ubuntu.com/releases/22.04/release/" 2>/dev/null || true
}

setup_local() {
    print_warning "Setting up LOCAL testing environment"
    print_warning "This will capture data from YOUR Mac!"
    print_warning "Only use for testing macOS-specific features"

    read -p "Are you sure you want to continue? (yes/no): " confirm
    if [ "$confirm" != "yes" ]; then
        echo "Aborting."
        exit 0
    fi

    echo -e "\n${GREEN}Creating Python virtual environment...${NC}"
    python3 -m venv venv
    source venv/bin/activate

    echo "Installing dependencies..."
    pip install --upgrade pip
    pip install -e ".[all,dev]"

    print_success "Dependencies installed"

    # Create safe local config
    cat > config/local_safe.yaml <<EOF
# SAFE LOCAL TESTING CONFIG - Limited features only
encryption:
  enabled: false

transport:
  method: "file"
  file:
    output_path: "./test_output.jsonl"

stealth:
  enabled: false

rootkit:
  enabled: false

harvest:
  enabled: false  # DO NOT harvest real credentials

fleet:
  enabled: false

capture:
  keyboard:
    enabled: true
    max_buffer: 20

  screenshot:
    enabled: false  # Don't capture real screen

  clipboard:
    enabled: false  # Don't capture real clipboard

  window:
    enabled: true

  mouse:
    enabled: false

  audio:
    enabled: false

general:
  log_level: "DEBUG"
  log_file: "./logs/local_test.log"

storage:
  sqlite_path: "./data/local_test.db"
EOF

    print_success "Safe local config created: config/local_safe.yaml"

    echo -e "\n${YELLOW}To test locally:${NC}"
    echo "  1. Run in dry-run mode: python main.py -c config/local_safe.yaml --dry-run"
    echo "  2. Monitor logs: tail -f logs/local_test.log"
    echo "  3. View output: cat test_output.jsonl | jq"
    echo "  4. Cleanup: python main.py --self-destruct"
    echo ""
    print_warning "REMEMBER: This captures YOUR keystrokes!"
}

run_tests() {
    echo -e "\n${GREEN}Running test suite...${NC}\n"

    if [ ! -d "venv" ]; then
        python3 -m venv venv
        source venv/bin/activate
        pip install -e ".[dev]"
    else
        source venv/bin/activate
    fi

    python -m pytest tests/ -v --tb=short
}

show_help() {
    cat <<EOF
Usage: ./test-setup.sh [OPTION]

Options:
  docker    Set up isolated Docker testing environment (RECOMMENDED)
  vm        Guide for VM testing setup
  local     Set up local testing (CAUTION: captures YOUR data)
  test      Run automated test suite
  help      Show this help message

Examples:
  ./test-setup.sh docker    # Quick start with Docker
  ./test-setup.sh test      # Run tests only

For more details, see TESTING_GUIDE.md
EOF
}

main() {
    print_banner

    if [ $# -eq 0 ]; then
        show_help
        exit 0
    fi

    case "$1" in
        docker)
            check_dependencies
            setup_docker
            ;;
        vm)
            check_dependencies
            setup_vm
            ;;
        local)
            check_dependencies
            setup_local
            ;;
        test)
            check_dependencies
            run_tests
            ;;
        help|--help|-h)
            show_help
            ;;
        *)
            print_error "Unknown option: $1"
            show_help
            exit 1
            ;;
    esac
}

main "$@"
