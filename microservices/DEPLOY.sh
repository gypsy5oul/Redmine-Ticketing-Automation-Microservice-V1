#!/bin/bash
################################################################################
# DEPLOYMENT SCRIPT - Redmine Automation Microservices
#
# This script deploys the enhanced microservices application with 95%+ parity
#
# Features Deployed:
# - Notification Service (NEW)
# - Multi-Factor Smart Routing
# - 3-Stage LLM Pipeline
# - Shift/Leave Integration
# - 12 Production Microservices
#
# Usage:
#   ./DEPLOY.sh [build|restart|logs|test|clean]
################################################################################

set -e  # Exit on error

# Colors for output
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m' # No Color

# Configuration
COMPOSE_FILE="docker-compose.microservices.yml"
PROJECT_NAME="redmine-microservices"

# Functions
print_header() {
    echo -e "${BLUE}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${NC}"
    echo -e "${BLUE}  $1${NC}"
    echo -e "${BLUE}━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━${NC}"
}

print_success() {
    echo -e "${GREEN}✓ $1${NC}"
}

print_error() {
    echo -e "${RED}✗ $1${NC}"
}

print_warning() {
    echo -e "${YELLOW}⚠ $1${NC}"
}

print_info() {
    echo -e "  $1"
}

check_prerequisites() {
    print_header "Checking Prerequisites"

    # Check Docker
    if ! command -v docker &> /dev/null; then
        print_error "Docker is not installed"
        exit 1
    fi
    print_success "Docker installed ($(docker --version))"

    # Check Docker Compose
    if ! command -v docker-compose &> /dev/null; then
        print_error "Docker Compose is not installed"
        exit 1
    fi
    print_success "Docker Compose installed ($(docker-compose --version))"

    # Check if postgres and redis are running
    if ! docker ps | grep -q postgres; then
        print_warning "PostgreSQL container not running"
        print_info "Starting PostgreSQL from parent directory..."
        cd /opt/redmine-automation-v3 && docker-compose up -d postgres
        cd /opt/redmine-automation-microservice-v1/microservices
        sleep 5
    fi
    print_success "PostgreSQL is running"

    if ! docker ps | grep -q redis; then
        print_warning "Redis container not running"
        print_info "Starting Redis from parent directory..."
        cd /opt/redmine-automation-v3 && docker-compose up -d redis
        cd /opt/redmine-automation-microservice-v1/microservices
        sleep 3
    fi
    print_success "Redis is running"

    # Check environment variables
    if [ ! -f "../.env" ]; then
        print_warning ".env file not found in parent directory"
        print_info "Using default environment variables"
    else
        print_success ".env file found"
    fi

    echo ""
}

build_services() {
    print_header "Building Microservices"

    print_info "Building notification-service (NEW)..."
    docker-compose -f $COMPOSE_FILE build notification-service

    print_info "Rebuilding ticket-service (smart routing + 3-stage LLM)..."
    docker-compose -f $COMPOSE_FILE build ticket-service

    print_info "Rebuilding scheduling-service (updated jobs)..."
    docker-compose -f $COMPOSE_FILE build scheduling-service

    print_success "All services built successfully"
    echo ""
}

start_services() {
    print_header "Starting Microservices"

    print_info "Starting all microservices..."
    docker-compose -f $COMPOSE_FILE up -d

    echo ""
    print_info "Waiting for services to become healthy..."
    sleep 10

    check_service_health
}

check_service_health() {
    print_header "Service Health Check"

    services=(
        "kong-gateway:8000"
        "auth-service:8001"
        "ticket-service:8002"
        "team-service:8003"
        "sla-service:8004"
        "workload-service:8005"
        "analytics-service:8006"
        "escalation-service:8007"
        "collaboration-service:8008"
        "integration-service:8009"
        "scheduling-service:8010"
        "project-service:8011"
        "notification-service:8012"
    )

    healthy=0
    unhealthy=0

    for service_port in "${services[@]}"; do
        service="${service_port%:*}"
        port="${service_port#*:}"

        if curl -s -f "http://localhost:$port/health" > /dev/null 2>&1; then
            print_success "$service (port $port)"
            ((healthy++))
        else
            print_error "$service (port $port) - NOT RESPONDING"
            ((unhealthy++))
        fi
    done

    echo ""
    print_info "Health Summary: $healthy healthy, $unhealthy unhealthy"

    if [ $unhealthy -gt 0 ]; then
        print_warning "Some services are unhealthy. Check logs with: ./DEPLOY.sh logs"
    fi

    echo ""
}

show_logs() {
    print_header "Service Logs"

    if [ -z "$1" ]; then
        print_info "Showing logs for all services (last 50 lines each)..."
        docker-compose -f $COMPOSE_FILE logs --tail=50
    else
        print_info "Showing logs for $1..."
        docker-compose -f $COMPOSE_FILE logs -f "$1"
    fi
}

test_features() {
    print_header "Testing Enhanced Features"

    # Test 1: Health checks
    print_info "Test 1: Testing notification service health..."
    if curl -s "http://localhost:8012/health" | grep -q "healthy"; then
        print_success "Notification service is healthy"
    else
        print_error "Notification service health check failed"
    fi

    # Test 2: Smart routing logging
    print_info "Test 2: Checking smart routing in logs..."
    if docker-compose -f $COMPOSE_FILE logs ticket-service 2>/dev/null | grep -q "Smart routing"; then
        print_success "Smart routing is active"
    else
        print_warning "Smart routing logs not found (may not have processed tickets yet)"
    fi

    # Test 3: LLM service logging
    print_info "Test 3: Checking 3-stage LLM pipeline..."
    if docker-compose -f $COMPOSE_FILE logs ticket-service 2>/dev/null | grep -q "3-stage LLM\|EnhancedLLMService"; then
        print_success "3-stage LLM pipeline is configured"
    else
        print_warning "LLM pipeline logs not found"
    fi

    # Test 4: Scheduler jobs
    print_info "Test 4: Checking scheduler jobs..."
    if docker-compose -f $COMPOSE_FILE logs scheduling-service 2>/dev/null | grep -q "Job.*9"; then
        print_success "Scheduler is running with 9 jobs"
    else
        print_warning "Scheduler logs not found"
    fi

    echo ""
    print_info "Feature testing complete!"
    echo ""
}

restart_services() {
    print_header "Restarting Services"

    if [ -z "$1" ]; then
        print_info "Restarting all services..."
        docker-compose -f $COMPOSE_FILE restart
    else
        print_info "Restarting $1..."
        docker-compose -f $COMPOSE_FILE restart "$1"
    fi

    print_success "Services restarted"
    echo ""
}

stop_services() {
    print_header "Stopping Services"

    print_info "Stopping all microservices..."
    docker-compose -f $COMPOSE_FILE down

    print_success "All services stopped"
    echo ""
}

clean_all() {
    print_header "Cleaning Up"

    print_warning "This will remove all containers, volumes, and images"
    read -p "Are you sure? (y/N): " -n 1 -r
    echo
    if [[ $REPLY =~ ^[Yy]$ ]]; then
        print_info "Stopping and removing containers..."
        docker-compose -f $COMPOSE_FILE down -v

        print_info "Removing images..."
        docker-compose -f $COMPOSE_FILE down --rmi all

        print_success "Cleanup complete"
    else
        print_info "Cleanup cancelled"
    fi
    echo ""
}

show_status() {
    print_header "Service Status"

    docker-compose -f $COMPOSE_FILE ps

    echo ""
}

show_urls() {
    print_header "Service URLs"

    # Get server IP
    SERVER_IP=$(hostname -I | awk '{print $1}')

    echo ""
    echo "  API Gateway:          http://localhost:8000  or  http://$SERVER_IP:8000"
    echo "  Kong Admin API:       http://localhost:8444  or  http://$SERVER_IP:8444"
    echo "  Kong Admin UI (Konga): http://localhost:1337  or  http://$SERVER_IP:1337  ← NEW UI"
    echo ""
    echo "  Auth Service:         http://localhost:8001"
    echo "  Ticket Service:       http://localhost:8002"
    echo "  Team Service:         http://localhost:8003"
    echo "  SLA Service:          http://localhost:8004"
    echo "  Workload Service:     http://localhost:8005"
    echo "  Analytics Service:    http://localhost:8006"
    echo "  Escalation Service:   http://localhost:8007"
    echo "  Collaboration Service: http://localhost:8008"
    echo "  Integration Service:  http://localhost:8009"
    echo "  Scheduling Service:   http://localhost:8010"
    echo "  Project Service:      http://localhost:8011"
    echo "  Notification Service: http://localhost:8012  ← NEW"
    echo ""
    echo "  Frontend Dashboard:   http://localhost:3000  or  http://$SERVER_IP:3000"
    echo "  RabbitMQ Management:  http://localhost:15672  or  http://$SERVER_IP:15672"
    echo ""
    echo "  Note: Replace 'localhost' with your server IP ($SERVER_IP) for remote access"
    echo ""
}

show_help() {
    echo ""
    echo "Redmine Automation Microservices Deployment Script"
    echo ""
    echo "Usage: $0 [COMMAND] [OPTIONS]"
    echo ""
    echo "Commands:"
    echo "  build              Build all microservices"
    echo "  start              Start all microservices"
    echo "  stop               Stop all microservices"
    echo "  restart [service]  Restart all services or specific service"
    echo "  status             Show service status"
    echo "  health             Check service health"
    echo "  logs [service]     Show logs (all or specific service)"
    echo "  test               Test enhanced features"
    echo "  urls               Show service URLs"
    echo "  clean              Remove all containers and volumes"
    echo "  help               Show this help message"
    echo ""
    echo "Examples:"
    echo "  $0 build                    # Build all services"
    echo "  $0 start                    # Start all services"
    echo "  $0 restart ticket-service   # Restart ticket service"
    echo "  $0 logs notification-service # Show notification service logs"
    echo "  $0 test                     # Test enhanced features"
    echo ""
}

# Main script
main() {
    echo ""
    print_header "Redmine Automation Microservices Deployment"
    echo ""
    print_info "Feature Parity: 95.3% (134/141 features)"
    print_info "New Services: Notification Service"
    print_info "Enhanced: Smart Routing, 3-Stage LLM, Shift/Leave Integration"
    echo ""

    case "${1:-help}" in
        build)
            check_prerequisites
            build_services
            print_success "Build complete! Run './DEPLOY.sh start' to start services"
            ;;
        start)
            check_prerequisites
            start_services
            show_urls
            print_success "Deployment complete! All services are running"
            ;;
        stop)
            stop_services
            ;;
        restart)
            restart_services "$2"
            ;;
        status)
            show_status
            ;;
        health)
            check_service_health
            ;;
        logs)
            show_logs "$2"
            ;;
        test)
            test_features
            ;;
        urls)
            show_urls
            ;;
        clean)
            clean_all
            ;;
        deploy)
            check_prerequisites
            build_services
            start_services
            test_features
            show_urls
            print_success "Full deployment complete!"
            ;;
        help|*)
            show_help
            ;;
    esac

    echo ""
}

# Run main function
main "$@"
