---
name: architecture
description: Skill de arquitectura de software: microservicios, DDD, CQRS, event sourcing, patrones de diseño y más.
---

# Architecture

---
## Adapter Pattern TypeScript

# Skill: Adapter Pattern in TypeScript

## Purpose
To allow incompatible interfaces to work together by wrapping an object in an adapter that translates its interface into one that a client expects.

## When to Use
- When integrating a third-party library whose interface doesn't match your application's internal requirements.
- When you want to standardize multiple different implementations of a service (e.g., different payment gateways).
- When you need to provide a stable interface while the underlying dependency is subject to change.

## Procedure

### 1. Define the Target Interface
This is the interface your application expects to use.

```typescript
// logger.interface.ts
export interface ILogger {
  log(message: string): void;
  error(message: string): void;
}
```

### 2. The Incompatible Service (Adaptee)
An external library or old code with a different interface.

```typescript
// legacy-logger.ts
export class LegacyLogger {
  printMessage(msg: string) {
    console.log(`[LEGACY]: ${msg}`);
  }

  reportFailure(err: string) {
    console.error(`[LEGACY ERROR]: ${err}`);
  }
}
```

### 3. Implement the Adapter
The adapter implements the `Target` interface and delegates work to the `Adaptee`.

```typescript
// logger-adapter.ts
import { ILogger } from './logger.interface';
import { LegacyLogger } from './legacy-logger';

export class LoggerAdapter implements ILogger {
  private legacyLogger: LegacyLogger;

  constructor(legacyLogger: LegacyLogger) {
    this.legacyLogger = legacyLogger;
  }

  log(message: string): void {
    // Translate the call
    this.legacyLogger.printMessage(message);
  }

  error(message: string): void {
    // Translate the call
    this.legacyLogger.reportFailure(message);
  }
}
```

### 4. Usage in Client Code
The client only knows about the `ILogger` interface.

```typescript
function app(logger: ILogger) {
  logger.log("Application started");
}

const legacy = new LegacyLogger();
const adapter = new LoggerAdapter(legacy);

app(adapter);
```

## Constraints
- **Complexity**: Don't use the pattern if you can easily modify the original class to match the interface.
- **Performance**: While negligible, the extra layer of indirection adds a tiny overhead.
- **Single Responsibility**: The adapter should only focus on translation, not adding new business logic.

## Expected Output
A wrapper class that successfully bridges two incompatible interfaces, allowing them to communicate without changing their existing code.


---
## API Gateway Pattern

# Skill: API Gateway Pattern

## Purpose
To provide a single entry point for microservices by implementing a centralized API gateway that handles routing, authentication, rate limiting, and cross-cutting concerns.

## When to Use
- When building microservices architectures
- When you need a single entry point for multiple services
- When implementing cross-cutting concerns like auth, logging, rate limiting
- When aggregating responses from multiple services

## Procedure

### 1. Basic API Gateway Setup
Implement a basic API gateway with routing.

```python
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from httpx import AsyncClient
import logging
from typing import Dict, Any
import asyncio

class APIGateway:
    """API Gateway for microservices."""

    def __init__(self):
        self.app = FastAPI(title="API Gateway")
        self.services: Dict[str, str] = {}
        self.client = AsyncClient()
        self.logger = logging.getLogger("APIGateway")

        # Setup middleware
        self._setup_middleware()

        # Setup routes
        self._setup_routes()

    def _setup_middleware(self):
        """Setup gateway middleware."""
        @self.app.middleware("http")
        async def log_requests(request: Request, call_next):
            start_time = asyncio.get_event_loop().time()

            # Log request
            self.logger.info(f"Incoming request: {request.method} {request.url.path}")

            # Process request
            response = await call_next(request)
            process_time = asyncio.get_event_loop().time() - start_time

            self.logger.info(f"Request completed in {process_time:.3f}s")

            response.headers["X-Process-Time"] = str(process_time)
            return response

    def _setup_routes(self):
        """Setup gateway routes."""

        @self.app.get("/health")
        async def health_check():
            return {"status": "healthy", "gateway": "API Gateway v1.0"}

        @self.app.api_route("/{service}/{path:path}", methods=["GET", "POST", "PUT", "DELETE"])
        async def proxy_request(service: str, path: str, request: Request):
            """Proxy request to appropriate service."""
            if service not in self.services:
                raise HTTPException(status_code=404, detail=f"Service '{service}' not found")

            service_url = self.services[service]
            target_url = f"{service_url}/{path}"

            # Forward request
            body = await request.body()
            headers = dict(request.headers)

            try:
                response = await self.client.request(
                    method=request.method,
                    url=target_url,
                    headers=headers,
                    content=body,
                    timeout=30.0
                )

                return JSONResponse(
                    content=response.json(),
                    status_code=response.status_code,
                    headers=dict(response.headers)
                )

            except Exception as e:
                self.logger.error(f"Error proxying request: {str(e)}")
                raise HTTPException(status_code=503, detail="Service unavailable")

    def register_service(self, name: str, url: str):
        """Register a microservice."""
        self.services[name] = url
        self.logger.info(f"Registered service: {name} -> {url}")

    def get_app(self):
        """Get FastAPI application."""
        return self.app

# Usage
gateway = APIGateway()

# Register services
gateway.register_service("users", "http://localhost:8001")
gateway.register_service("products", "http://localhost:8002")
gateway.register_service("orders", "http://localhost:8003")

app = gateway.get_app()
```

### 2. Authentication and Authorization
Implement authentication middleware.

```python
from fastapi import Security, HTTPException, status
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
import jwt
from datetime import datetime, timedelta

security = HTTPBearer()

class AuthMiddleware:
    """Authentication middleware for API Gateway."""

    def __init__(self, secret_key: str, algorithm: str = "HS256"):
        self.secret_key = secret_key
        self.algorithm = algorithm

    def create_token(self, user_id: str, permissions: list, expires_delta: timedelta = None):
        """Create JWT token."""
        if expires_delta:
            expire = datetime.utcnow() + expires_delta
        else:
            expire = datetime.utcnow() + timedelta(hours=1)

        payload = {
            "user_id": user_id,
            "permissions": permissions,
            "exp": expire
        }

        return jwt.encode(payload, self.secret_key, algorithm=self.algorithm)

    def verify_token(self, token: str) -> Dict[str, Any]:
        """Verify JWT token."""
        try:
            payload = jwt.decode(token, self.secret_key, algorithms=[self.algorithm])
            return payload
        except jwt.ExpiredSignatureError:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Token expired"
            )
        except jwt.JWTError:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid token"
            )

    def check_permission(self, required_permission: str):
        """Check if user has required permission."""
        async def permission_checker(credentials: HTTPAuthorizationCredentials = Security(security)):
            payload = self.verify_token(credentials.credentials)
            permissions = payload.get("permissions", [])

            if required_permission not in permissions:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail=f"Permission '{required_permission}' required"
                )

            return payload

        return permission_checker

# Integrate with gateway
auth_middleware = AuthMiddleware(secret_key="your-secret-key")

@gateway.app.get("/protected")
async def protected_endpoint(user_data: Dict = Depends(auth_middleware.check_permission("read:protected"))):
    return {"message": "Access granted", "user": user_data["user_id"]}
```

### 3. Rate Limiting
Implement rate limiting for API protection.

```python
from fastapi import Request, HTTPException
from collections import defaultdict
import time
from typing import Dict

class RateLimiter:
    """Rate limiter using sliding window algorithm."""

    def __init__(self, requests_per_minute: int = 60):
        self.requests_per_minute = requests_per_minute
        self.requests: Dict[str, list] = defaultdict(list)

    def is_allowed(self, key: str) -> bool:
        """Check if request is allowed."""
        now = time.time()
        minute_ago = now - 60

        # Remove old requests
        self.requests[key] = [
            req_time for req_time in self.requests[key]
            if req_time > minute_ago
        ]

        # Check if under limit
        if len(self.requests[key]) >= self.requests_per_minute:
            return False

        # Add current request
        self.requests[key].append(now)
        return True

class RateLimitMiddleware:
    """Rate limiting middleware."""

    def __init__(self, limiter: RateLimiter):
        self.limiter = limiter

    async def __call__(self, request: Request, call_next):
        """Process request with rate limiting."""
        # Use API key or IP address as key
        api_key = request.headers.get("X-API-Key", request.client.host)

        if not self.limiter.is_allowed(api_key):
            raise HTTPException(
                status_code=429,
                detail="Too many requests"
            )

        return await call_next(request)

# Integrate with gateway
rate_limiter = RateLimiter(requests_per_minute=60)
gateway.app.middleware("http")(RateLimitMiddleware(rate_limiter))
```

### 4. Service Aggregation
Implement response aggregation from multiple services.

```python
class ServiceAggregator:
    """Aggregate responses from multiple services."""

    def __init__(self, gateway: APIGateway):
        self.gateway = gateway

    async def aggregate_user_data(self, user_id: str) -> Dict[str, Any]:
        """Aggregate user data from multiple services."""
        tasks = [
            self.fetch_user_profile(user_id),
            self.fetch_user_orders(user_id),
            self.fetch_user_recommendations(user_id)
        ]

        results = await asyncio.gather(*tasks, return_exceptions=True)

        return {
            "user_id": user_id,
            "profile": results[0] if not isinstance(results[0], Exception) else None,
            "orders": results[1] if not isinstance(results[1], Exception) else None,
            "recommendations": results[2] if not isinstance(results[2], Exception) else None
        }

    async def fetch_user_profile(self, user_id: str) -> Dict[str, Any]:
        """Fetch user profile."""
        service_url = self.gateway.services.get("users")
        if not service_url:
            raise ValueError("Users service not found")

        response = await self.gateway.client.get(f"{service_url}/users/{user_id}")
        return response.json()

    async def fetch_user_orders(self, user_id: str) -> Dict[str, Any]:
        """Fetch user orders."""
        service_url = self.gateway.services.get("orders")
        if not service_url:
            raise ValueError("Orders service not found")

        response = await self.gateway.client.get(f"{service_url}/orders/{user_id}")
        return response.json()

    async def fetch_user_recommendations(self, user_id: str) -> Dict[str, Any]:
        """Fetch user recommendations."""
        service_url = self.gateway.services.get("products")
        if not service_url:
            raise ValueError("Products service not found")

        response = await self.gateway.client.get(f"{service_url}/recommendations/{user_id}")
        return response.json()

# Add aggregation endpoint
aggregator = ServiceAggregator(gateway)

@gateway.app.get("/aggregate/user/{user_id}")
async def aggregate_user_endpoint(user_id: str):
    """Aggregate user data."""
    return await aggregator.aggregate_user_data(user_id)
```

### 5. Circuit Breaker Pattern
Implement circuit breaker for fault tolerance.

```python
from enum import Enum
import asyncio

class CircuitState(Enum):
    CLOSED = "closed"  # Normal operation
    OPEN = "open"      # Failing, reject requests
    HALF_OPEN = "half_open"  # Testing if service recovered

class CircuitBreaker:
    """Circuit breaker for service resilience."""

    def __init__(self, failure_threshold: int = 5, timeout: int = 60):
        self.failure_threshold = failure_threshold
        self.timeout = timeout
        self.failure_count = 0
        self.state = CircuitState.CLOSED
        self.last_failure_time = None

    def record_success(self):
        """Record successful request."""
        self.failure_count = 0
        if self.state == CircuitState.HALF_OPEN:
            self.state = CircuitState.CLOSED

    def record_failure(self):
        """Record failed request."""
        self.failure_count += 1
        self.last_failure_time = time.time()

        if self.failure_count >= self.failure_threshold:
            self.state = CircuitState.OPEN

    def can_attempt(self) -> bool:
        """Check if request can be attempted."""
        if self.state == CircuitState.CLOSED:
            return True

        if self.state == CircuitState.OPEN:
            if time.time() - self.last_failure_time > self.timeout:
                self.state = CircuitState.HALF_OPEN
                return True
            return False

        return True  # HALF_OPEN state

class CircuitBreakerMiddleware:
    """Circuit breaker middleware."""

    def __init__(self):
        self.circuit_breakers: Dict[str, CircuitBreaker] = {}

    def get_breaker(self, service_name: str) -> CircuitBreaker:
        """Get or create circuit breaker for service."""
        if not service_name in self.circuit_breakers:
            self.circuit_breakers[service_name] = CircuitBreaker()
        return self.circuit_breakers[service_name]

    async def call_with_breaker(self, service_name: str, callable_func, *args, **kwargs):
        """Call service with circuit breaker protection."""
        breaker = self.get_breaker(service_name)

        if not breaker.can_attempt():
            raise HTTPException(
                status_code=503,
                detail=f"Service '{service_name}' is temporarily unavailable"
            )

        try:
            result = await callable_func(*args, **kwargs)
            breaker.record_success()
            return result
        except Exception as e:
            breaker.record_failure()
            raise e

# Usage
circuit_breaker = CircuitBreakerMiddleware()

@gateway.app.get("/products/{product_id}")
async def get_product(product_id: str):
    """Get product with circuit breaker protection."""
    async def fetch_product():
        service_url = gateway.services.get("products")
        response = await gateway.client.get(f"{service_url}/products/{product_id}")
        return response.json()

    return await circuit_breaker.call_with_breaker("products", fetch_product)
```

### 6. Configuration and Service Discovery
Implement service discovery and configuration management.

```python
import consul

class ServiceRegistry:
    """Service registry using Consul."""

    def __init__(self, consul_host: str = "localhost", consul_port: int = 8500):
        self.consul = consul.Consul(host=consul_host, port=consul_port)
        self.logger = logging.getLogger("ServiceRegistry")

    def register_service(self, service_name: str, service_id: str, address: str, port: int):
        """Register service with Consul."""
        self.consul.agent.service.register(
            name=service_name,
            service_id=service_id,
            address=address,
            port=port,
            check=consul.Check.http(f"http://{address}:{port}/health", interval="10s")
        )
        self.logger.info(f"Registered service: {service_name} ({service_id})")

    def deregister_service(self, service_id: str):
        """Deregister service from Consul."""
        self.consul.agent.service.deregister(service_id)
        self.logger.info(f"Deregistered service: {service_id}")

    def discover_service(self, service_name: str) -> list:
        """Discover service instances."""
        _, services = self.consul.health.service(service_name, passing=True)

        instances = []
        for service in services:
            instance = {
                "id": service["Service"]["ID"],
                "address": service["Service"]["Address"],
                "port": service["Service"]["Port"]
            }
            instances.append(instance)

        return instances

    def get_service_url(self, service_name: str) -> str:
        """Get service URL (load balanced)."""
        instances = self.discover_service(service_name)
        if not instances:
            raise ValueError(f"No healthy instances found for {service_name}")

        # Simple round-robin selection
        instance = instances[0]  # Could implement proper load balancing
        return f"http://{instance['address']}:{instance['port']}"

# Integrate service discovery with gateway
service_registry = ServiceRegistry()

# Auto-discover and register services
async def refresh_services():
    """Refresh service registry."""
    service_names = ["users", "products", "orders"]

    for service_name in service_names:
        try:
            service_url = service_registry.get_service_url(service_name)
            gateway.register_service(service_name, service_url)
        except ValueError as e:
            gateway.logger.warning(f"Service {service_name} not available: {str(e)}")

# Schedule periodic refresh
# asyncio.create_task(periodic_refresh())
```

## Constraints
- **Single Point of Failure**: API gateway can become a bottleneck - implement high availability
- **Performance**: Gateway adds latency - optimize routing and caching
- **Complexity**: Gateway logic can become complex - keep it focused
- **Scalability**: Design gateway to scale horizontally
- **Security**: Implement proper authentication and authorization
- **Monitoring**: Monitor gateway performance and service health

## Expected Output
A robust API gateway that provides single entry point, authentication, rate limiting, service aggregation, and fault tolerance for microservices architecture.


---
## Authentication Strategy Selection

# Authentication Strategy Selection

## Strategies
1. **Session-Based**: Server stores session ID in cookie/DB. Simple, stateful. Good for monoliths.
2. **JWT (Stateless)**: Server signs token, client stores it. Good for microservices/mobile. Harder to revoke.
3. **OAuth/OIDC**: Delegated auth (Login with Google). Best for user convenience and security.
4. **Passwordless**: Magic links, OTPs. Reduces friction.

## Security Considerations
- Always use HTTPS.
- Store passwords using bcrypt/argon2.
- Use `httpOnly` and `secure` cookies for storage where possible to prevent XSS.


---
## BFF Pattern Implementation

# BFF Pattern Implementation (Backend for Frontend)

## Overview
A BFF is a dedicated backend service for a specific frontend (e.g., Web BFF, Mobile BFF).

## Problem
Different frontends have different data needs. A "one-size-fits-all" API might over-fetch for mobile or under-fetch for desktop.

## Solution
- The BFF calls downstream microservices and aggregates/formats data specifically for its frontend.
- Handles authentication, caching, and protocol translation (e.g., gRPC to JSON).

## When to use
- You have multiple client types (Web, iOS, Android) with significantly different UI requirements.

## Procedure

### 1. Define Client-Specific Requirements
Identify the unique data needs for each client (Web vs. Mobile).
- **Web**: Full dashboard, complex tables, many fields.
- **Mobile**: Minimalist view, paginated lists, essential fields only (to save bandwidth).

### 2. Implementation: Aggregation Logic
The BFF calls multiple downstream services and merges the results.

```typescript
// Web BFF - Express/TypeScript
router.get('/dashboard', async (req, res) => {
  const [userProfile, recentOrders, notifications] = await Promise.all([
    userService.getProfile(req.userId),
    orderService.getRecent(req.userId),
    notificationService.getUnread(req.userId)
  ]);

  res.json({
    user: { name: userProfile.name, avatar: userProfile.avatar },
    orders: recentOrders.map(o => ({ id: o.id, total: o.price })),
    alerts: notifications.length
  });
});
```

### 3. Protocol Translation
Convert internal protocols (like gRPC) to client-friendly JSON/REST or GraphQL.

```typescript
// Translating gRPC to JSON
async function getProduct(id: string) {
  const grpcResponse = await productGrpcClient.getProduct({ id });
  return {
    id: grpcResponse.uuid,
    name: grpcResponse.title,
    price: grpcResponse.amount / 100 // Convert cents to dollars
  };
}
```

### 4. Client-Specific Authentication
Handle different auth flows (e.g., Session cookies for Web, JWT for Mobile).

```typescript
// Mobile BFF - JWT Validation
app.use((req, res, next) => {
  const token = req.headers.authorization;
  if (!isValidMobileToken(token)) return res.status(401).send();
  next();
});
```

## Constraints
- **Avoid Business Logic**: Business logic should stay in the downstream microservices; the BFF is for **formatting and aggregation**.
- **Latency**: Parallelize downstream calls (`Promise.all`) to avoid "waterfall" latency.
- **Resilience**: Implement timeouts and circuit breakers for downstream dependencies.

## Expected Output
A middleware service that optimizes communication between specific frontend clients and the backend ecosystem, reducing payload sizes and simplifying frontend logic.


---
## Clean Architecture Node

# Skill: Clean Architecture in Node.js

## Purpose
To decouple business logic from frameworks, databases, and external tools, making the application easier to test and maintain over time.

## When to Use
- When building complex enterprise applications.
- When you want to ensure the business logic can survive changes in the database (e.g., SQL to NoSQL) or framework (e.g., Express to NestJS).
- When you need high testability of core business rules.

## Procedure

### 1. Structure the Directory (Layers)
Organize the code into four distinct layers:
- **Entities**: Enterprise business rules (Plain objects/classes).
- **Use Cases**: Application-specific business rules.
- **Interface Adapters**: Controllers, Gateways, Presenters.
- **Frameworks & Drivers**: Express, TypeORM, External APIs.

### 2. Implementation: The Entity
```typescript
// src/domain/entities/User.ts
export class User {
  constructor(
    public readonly id: string,
    public readonly email: string,
    public readonly passwordHash: string
  ) {}

  public validateEmail() {
    return this.email.includes('@');
  }
}
```

### 3. Implementation: The Use Case
Use cases should only depend on abstractions (interfaces).

```typescript
// src/application/use-cases/CreateUser.ts
import { User } from '../../domain/entities/User';

export interface UserRepository {
  save(user: User): Promise<void>;
  findByEmail(email: string): Promise<User | null>;
}

export class CreateUser {
  constructor(private userRepository: UserRepository) {}

  async execute(data: any) {
    const user = new User(Date.now().toString(), data.email, data.password);
    if (!user.validateEmail()) throw new Error('Invalid email');

    await this.userRepository.save(user);
  }
}
```

### 4. Implementation: The Adapter (Repository)
Implement the interface defined in the application layer.

```typescript
// src/infrastructure/repositories/SqlUserRepository.ts
import { UserRepository } from '../../application/use-cases/CreateUser';
import { User } from '../../domain/entities/User';

export class SqlUserRepository implements UserRepository {
  async save(user: User): Promise<void> {
    // DB logic using Prisma/TypeORM
  }

  async findByEmail(email: string): Promise<User | null> {
    return null;
  }
}
```

### 5. Dependency Injection
Wire everything together in the outermost layer.

```typescript
// src/main.ts
const userRepository = new SqlUserRepository();
const createUserUseCase = new CreateUser(userRepository);
const userController = new UserController(createUserUseCase);
```

## Constraints
- **Dependency Rule**: Dependencies must only point **inwards** (Infrastructure -> Application -> Domain).
- **No Frameworks in Domain**: Domain entities should be pure TypeScript/JavaScript.
- **Testing**: Use cases should be tested with mocks of the repositories.

## Expected Output
A decoupled codebase where the core logic is independent of the UI and Database choices.


---
## CQRS Implementation

# Skill: CQRS (Command Query Responsibility Segregation) Implementation

## Purpose
To separate read and write operations using CQRS pattern for scalability, performance, and flexibility.

## When to Use
- When you have high read/write ratio discrepancies
- For complex business domains
- When you need different data models for reading and writing
- For event-driven architectures
- When scaling read-heavy applications

## Procedure

### 1. Define Commands and Queries
Separate command and query models.

```typescript
// Command Models
interface CreateProductCommand {
  type: 'CREATE_PRODUCT';
  name: string;
  description: string;
  price: number;
  category: string;
}

interface UpdateProductCommand {
  type: 'UPDATE_PRODUCT';
  id: string;
  name?: string;
  description?: string;
  price?: number;
  category?: string;
}

interface DeleteProductCommand {
  type: 'DELETE_PRODUCT';
  id: string;
}

type ProductCommand = CreateProductCommand | UpdateProductCommand | DeleteProductCommand;

// Query Models
interface GetProductQuery {
  id: string;
}

interface ListProductsQuery {
  category?: string;
  minPrice?: number;
  maxPrice?: number;
  page?: number;
  limit?: number;
}

interface ProductDTO {
  id: string;
  name: string;
  description: string;
  price: number;
  category: string;
  createdAt: string;
  updatedAt: string;
}
```

### 2. Command Handlers
Implement command handlers for write operations.

```typescript
import { v4 as uuidv4 } from 'uuid';

interface ProductEvent {
  id: string;
  type: string;
  aggregateId: string;
  data: any;
  timestamp: Date;
}

class ProductCommandHandler {
  private eventStore: ProductEvent[] = [];

  async handle(command: ProductCommand): Promise<string> {
    switch (command.type) {
      case 'CREATE_PRODUCT':
        return await this.createProduct(command);
      case 'UPDATE_PRODUCT':
        return await this.updateProduct(command);
      case 'DELETE_PRODUCT':
        return await this.deleteProduct(command);
      default:
        throw new Error('Unknown command type');
    }
  }

  private async createProduct(command: CreateProductCommand): Promise<string> {
    const productId = uuidv4();

    const event: ProductEvent = {
      id: uuidv4(),
      type: 'PRODUCT_CREATED',
      aggregateId: productId,
      data: {
        name: command.name,
        description: command.description,
        price: command.price,
        category: command.category
      },
      timestamp: new Date()
    };

    this.eventStore.push(event);
    await this.publishEvent(event);

    return productId;
  }

  private async updateProduct(command: UpdateProductCommand): Promise<string> {
    const productId = uuidv4();
    const event: ProductEvent = {
      id: uuidv4(),
      type: 'PRODUCT_UPDATED',
      aggregateId: command.id,
      data: {
        name: command.name,
        description: command.description,
        price: command.price,
        category: command.category
      },
      timestamp: new Date()
    };

    this.eventStore.push(event);
    await this.publishEvent(event);

    return command.id;
  }

  private async deleteProduct(command: DeleteProductCommand): Promise<string> {
    const event: ProductEvent = {
      id: uuidv4(),
      type: 'PRODUCT_DELETED',
      aggregateId: command.id,
      data: {},
      timestamp: new Date()
    };

    this.eventStore.push(event);
    await this.publishEvent(event);

    return command.id;
  }

  private async publishEvent(event: ProductEvent) {
    // Publish to event bus (Kafka, Redis, etc.)
    console.log('Publishing event:', event);
  }
}
```

### 3. Query Handlers
Implement query handlers for read operations.

```typescript
class ProductQueryHandler {
  private productReadModel: Map<string, ProductDTO> = new Map();

  async handleGetProduct(query: GetProductQuery): Promise<ProductDTO | null> {
    return this.productReadModel.get(query.id) || null;
  }

  async handleListProducts(query: ListProductsQuery): Promise<{ products: ProductDTO[], total: number }> {
    let products = Array.from(this.productReadModel.values());

    const page = query.page || 1;
    const limit = query.limit || 10;
    const start = (page - 1) * limit;
    const end = start + limit;
    const total = products.length;

    return {
      products: products.slice(start, end),
      total
    };
  }

  // Update read model from events
  async applyEvent(event: ProductEvent) {
    switch (event.type) {
      case 'PRODUCT_CREATED':
        this.productReadModel.set(event.aggregateId, {
          id: event.aggregateId,
          name: event.data.name,
          description: event.data.description,
          price: event.data.price,
          category: event.data.category,
          createdAt: event.timestamp.toISOString(),
          updatedAt: event.timestamp.toISOString()
        });
        break;
      case 'PRODUCT_UPDATED':
        const product = this.productReadModel.get(event.aggregateId);
        if (product) {
          this.productReadModel.set(event.aggregateId, {
            ...product,
            ...event.data,
            updatedAt: event.timestamp.toISOString()
          });
        }
        break;
      case 'PRODUCT_DELETED':
        this.productReadModel.delete(event.aggregateId);
        break;
    }
  }
}
```

### 4. API Controllers
Create controllers for commands and queries.

```typescript
import express from 'express';

const app = express();
app.use(express.json());

const commandHandler = new ProductCommandHandler();
const queryHandler = new ProductQueryHandler();

// Command endpoints
app.post('/products', async (req, res) => {
  try {
    const command: CreateProductCommand = {
      type: 'CREATE_PRODUCT',
      name: req.body.name,
      description: req.body.description,
      price: req.body.price,
      category: req.body.category
    };

    const productId = await commandHandler.handle(command);
    res.status(201).json({ id: productId });
  } catch (error) {
    res.status(400).json({ error: error.message });
  }
});

app.put('/products/:id', async (req, res) => {
  try {
    const command: UpdateProductCommand = {
      type: 'UPDATE_PRODUCT',
      id: req.params.id,
      name: req.body.name,
      description: req.body.description,
      price: req.body.price,
      category: req.body.category
    };

    const productId = await commandHandler.handle(command);
    res.status(201).json({ id: productId });
  } catch (error) {
    res.status(400).json({ error: error.message });
  }
});

app.delete('/products/:id', async (req, res) => {
  try {
    const command: DeleteProductCommand = {
      type: 'DELETE_PRODUCT',
      id: req.params.id
    };

    await commandHandler.handle(command);
    res.status(204).send();
  } catch (error) {
    res.status(400).json({ error: error.message });
  }
});

// Query endpoints
app.get('/products/:id', async (req, res) => {
  try {
    const query: GetProductQuery = { id: req.params.id };

    if (!product) {
      const product = await queryHandler.handleGetProduct(query);
    }

    res.json(product);
  } catch (error) {
    res.status(400).json({ error: error.message });
  }
});

app.get('/products', async (req, res) => {
  try {
    const query: ListProductsQuery = {
      category: req.query.category as string,
      minPrice: req.query.minPrice ? Number(req.query.minPrice) : undefined,
      maxPrice: req.query.maxPrice ? Number(req.query.maxPrice) : undefined,
      page: req.query.page ? Number(req.query.page) : undefined,
      limit: req.query.limit ? Number(req.query.limit) : undefined
    };

    const result = await queryHandler.handleListProducts(query);
    res.json(result);
  } catch (error) {
    res.status(400).json({ error: error.message });
  }
});

app.listen(3000, () => {
  console.log('CQRS Server running on port 3000');
});
```

## Best Practices
- **Separate Models**: Keep write and read models separate
- **Eventual Consistency**: Embrace eventual consistency for read models
- **Event Sourcing**: Combine with Event Sourcing for full history
- **Validation**: Validate commands before processing
- **Idempotency**: Make commands idempotent
- **Performance**: Optimize read models for queries (denormalize, use indexes)
- **Scalability**: Scale read and write sides independently
- **Monitoring**: Monitor sync between write and read models


---
## CQRS Pattern Implementation

# Skill: CQRS Pattern Implementation

## Purpose
To separate read and write operations into different models, allowing each to be optimized independently for performance, scalability, and security.

## When to Use
- In complex domains where the read model significantly differs from the write model.
- When high performance is required for reads (e.g., complex dashboards).
- When using Event Sourcing or distributed systems.

## Procedure

### 1. Define the Command (Write)
Commands represent the intent to change state.

```typescript
// commands/create-user.command.ts
export class CreateUserCommand {
  constructor(
    public readonly email: string,
    public readonly name: string
  ) {}
}
```

### 2. Implement the Command Handler
The handler performs the actual state change.

```typescript
// handlers/create-user.handler.ts
export class CreateUserHandler {
  async handle(command: CreateUserCommand) {
    // 1. Validate logic
    // 2. Persist to "Write Database"
    // 3. (Optional) Publish event to sync Read Model
    console.log(`Creating user: ${command.email}`);
  }
}
```

### 3. Define the Query (Read)
Queries represent the request to retrieve data.

```typescript
// queries/get-user-stats.query.ts
export class GetUserStatsQuery {
  constructor(public readonly userId: string) {}
}
```

### 4. Implement the Query Handler
The query handler fetches data from an optimized read model (e.g., a flattened SQL table or Redis).

```typescript
// handlers/get-user-stats.handler.ts
export class GetUserStatsHandler {
  async handle(query: GetUserStatsQuery) {
    // 1. Query optimized "Read Database"
    return { loginCount: 10, lastSeen: new Date() };
  }
}
```

### 5. Implementation: The Bus (Dispatcher)
A simple dispatcher to route commands/queries to their handlers.

```typescript
export class MessageBus {
  private handlers = new Map();

  register(type: any, handler: any) {
    this.handlers.set(type, handler);
  }

  async execute(message: any) {
    const handler = this.handlers.get(message.constructor);
    if (!handler) throw new Error('No handler registered');
    return await handler.handle(message);
  }
}
```

## Constraints
- **Separation**: Never modify data inside a Query. Never return data (except ID/Ack) from a Command.
- **Consistency**: Be aware of "Eventual Consistency" if the read and write databases are separate.
- **Complexity**: Do not use CQRS for simple CRUD applications.

## Expected Output
An architecture where the application's side-effects (Commands) and data retrieval (Queries) are handled by distinct, optimized paths.


---
## Database Selection SQL vs NoSQL

# Database Selection (SQL vs NoSQL)

## SQL (Relational)
- **Examples**: PostgreSQL, MySQL.
- **Use Case**: Structured data, complex relationships, transactions (ACID), reporting.
- **Schema**: Rigid, requires migrations.

## NoSQL (Non-Relational)
- **Examples**: MongoDB (Document), Redis (Key-Value), Cassandra (Wide-Column).
- **Use Case**: Unstructured data, high write throughput, horizontal scaling, flexible schema.
- **Schema**: Flexible/Schema-less.

## Selection
- Choose **SQL** by default for most business applications.
- Choose **NoSQL** for specific needs like caching (Redis), massive logs, or rapidly changing data structures.


---
## Domain Driven Design Basics

# Skill: Domain-Driven Design (DDD) Basics

## Purpose
To model complex software.

## When to Use
- Bounded contexts, aggregates, and repositories.
- When the specific requirement for Domain-Driven Design (DDD) Basics arises in the project.

## Procedure
1.  **Analysis**: Understand the requirements for Domain-Driven Design (DDD) Basics.
2.  **Implementation**:
    - Step 1: Initialize necessary configurations.
    - Step 2: Implement the core logic for Domain-Driven Design (DDD) Basics.
    - Step 3: Handle edge cases and errors.
3.  **Verification**:
    - Test the implementation.
    - Ensure it meets the project standards.

## Constraints
- Follow existing project coding standards.
- Ensure performance and security best practices are met.

## Expected Output
A working implementation of Domain-Driven Design (DDD) Basics with documentation and tests.


---
## Event Driven Architecture Basics

# Event-Driven Architecture Basics

## Overview
Services communicate by emitting and listening for events, rather than direct calls.

## Components
- **Producer**: Emits an event (e.g., "OrderPlaced").
- **Broker**: Routes events (e.g., RabbitMQ, Kafka, AWS SNS/SQS).
- **Consumer**: Reacts to the event (e.g., "SendEmail", "UpdateInventory").

## Benefits
- **Decoupling**: Producers don't know consumers.
- **Resilience**: If a consumer is down, events can be queued.
- **Scalability**: Add more consumers to process heavy loads.

## Challenges
- Eventual consistency.
- Debugging/Tracing flow.


---
## Event Sourcing Pattern

# Skill: Event Sourcing Pattern

## Purpose
To implement event sourcing architecture, where all changes to application state are stored as a sequence of events, enabling audit trails, temporal queries, and state reconstruction.

## When to Use
- When you need a complete audit trail of all changes
- For systems that require temporal queries (what was the state at time X?)
- When building event-driven systems or microservices
- For complex business processes that benefit from event replay
- When you need to debug by replaying past events

## Procedure

### 1. Define Events
Define immutable events that represent state changes.

```typescript
// events.ts
type UserEvent =
  | { type: 'USER_CREATED', id: string, name: string, email: string, timestamp: number }
  | { type: 'USER_UPDATED', id: string, name?: string, email?: string, timestamp: number }
  | { type: 'USER_DELETED', id: string, timestamp: number };

interface EventStore {
  append(aggregateId: string, events: UserEvent[]): Promise<void>;
  read(aggregateId: string): Promise<UserEvent[]>;
  readAll(): Promise<UserEvent[]>;
}
```

### 2. Implement Event Store
Create an event store to persist events.

```typescript
import { createClient } from 'redis';

class RedisEventStore implements EventStore {
  private client: ReturnType<typeof createClient>;

  constructor() {
    this.client = createClient();
  }

  async connect() {
    await this.client.connect();
  }

  async append(aggregateId: string, events: UserEvent[]): Promise<void> {
    const key = `events:${aggregateId}`;
    for (const event of events) {
      await this.client.rPush(key, JSON.stringify(event));
    }
    // Publish event for subscribers
    for (const event of events) {
      await this.client.publish('events', JSON.stringify(event));
    }
  }

  async read(aggregateId: string): Promise<UserEvent[]> {
    const key = `events:${aggregateId}`;
    const eventStrings = await this.client.lRange(key, 0, -1);
    return eventStrings.map(str => JSON.parse(str));
  }

  async readAll(): Promise<UserEvent[]> {
    const keys = await this.client.keys('events:*');
    const allEvents: UserEvent[] = [];
    for (const key of keys) {
      const eventStrings = await this.client.lRange(key, 0, -1);
      allEvents.push(...eventStrings.map(str => JSON.parse(str)));
    }
    return allEvents.sort((a, b) => a.timestamp - b.timestamp);
  }
}
```

### 3. Aggregate with Event Sourcing
Create an aggregate that reconstructs state from events.

```typescript
interface User {
  id: string;
  name: string;
  email: string;
  deleted: boolean;
}

class UserAggregate {
  private user: User | null = null;
  private pendingEvents: UserEvent[] = [];

  constructor(private eventStore: EventStore) {}

  async load(id: string): Promise<void> {
    const events = await this.eventStore.read(id);
    for (const event of events) {
      this.applyEvent(event);
    }
  }

  private applyEvent(event: UserEvent): void {
    switch (event.type) {
      case 'USER_CREATED':
        this.user = {
          id: event.id,
          name: event.name,
          email: event.email,
          deleted: false,
        };
        break;
      case 'USER_UPDATED':
        if (this.user) {
          if (event.name) this.user.name = event.name;
          if (event.email) this.user.email = event.email;
        }
        break;
      case 'USER_DELETED':
        if (this.user) {
          this.user.deleted = true;
        }
        break;
    }
  }

  create(id: string, name: string, email: string): void {
    if (this.user) throw new Error('User already exists');
    const event: UserEvent = {
      type: 'USER_CREATED',
      id,
      name,
      email,
      timestamp: Date.now(),
    };
    this.applyEvent(event);
    this.pendingEvents.push(event);
  }

  update(name?: string, email?: string): void {
    if (!this.user || this.user.deleted) throw new Error('User not found or deleted');
    const event: UserEvent = {
      type: 'USER_UPDATED',
      id,
      name,
      email,
      timestamp: Date.now(),
    };
    this.applyEvent(event);
    this.pendingEvents.push(event);
  }

  delete(): void {
    if (!this.user || this.user.deleted) throw new Error('User not found or deleted');
    const event: UserEvent = {
      type: 'USER_DELETED',
      id,
      timestamp: Date.now(),
    };
    this.applyEvent(event);
    this.pendingEvents.push(event);
  }

  async save(): Promise<void> {
    if (this.user && this.pendingEvents.length > 0) {
      await this.eventStore.append(this.user.id, this.pendingEvents);
      this.pendingEvents = [];
    }
  }

  getState(): User | null {
    return this.user;
  }
}
```

### 4. Projections (CQRS)
Build read models from events.

```typescript
class UserProjection {
  private users: Map<string, User> = new Map();

  constructor(private eventStore: EventStore) {}

  async rebuild(): Promise<void> {
    this.users.clear();
    const events = await this.eventStore.readAll();
    for (const event of events) {
      this.apply(event);
    }
  }

  private apply(event: UserEvent): void {
    switch (event.type) {
      case 'USER_CREATED':
        this.users.set(event.id, {
          id: event.id,
          name: event.name,
          email: event.email,
          deleted: false,
        });
        break;
      case 'USER_UPDATED':
        const user = this.users.get(event.id);
        if (user) {
          if (event.name) user.name = event.name;
          if (event.email) user.email = event.email;
        }
        break;
      case 'USER_DELETED':
        const deletedUser = this.users.get(event.id);
        if (deletedUser) {
          this.users.set(event.id, {
            ...deletedUser,
            deleted: true,
          });
        }
        break;
    }
  }

  getById(id: string): User | undefined {
    return this.users.get(id);
  }

  getAll(): User[] {
    return Array.from(this.users.values()).filter(u => !u.deleted);
  }
}
```

## Best Practices
- **Immutability**: Events should be immutable and never modified
- **Idempotency**: Applying events multiple times should have the same effect
- **Versioning**: Version events to handle schema changes
- **Snapshots**: Use snapshots to optimize loading large aggregates
- **Error Handling**: Handle concurrency with optimistic locking
- **Observability**: Monitor event store performance and consistency
- **Backup**: Regularly back up the event store
- **Testing**: Test event replay and aggregate behavior thoroughly


---
## Frontend Backend Communication Patterns

# Frontend-Backend Communication Patterns

## Overview
How the client and server exchange data.

## Patterns
1. **REST**: Resource-based, standard HTTP verbs. Good for caching and simplicity.
2. **GraphQL**: Client specifies data requirements. Good for complex relational data and minimizing over-fetching.
3. **WebSockets**: Full-duplex communication. Essential for real-time chat, notifications.
4. **gRPC**: High-performance RPC using Protocol Buffers. Good for microservices.
5. **Server-Sent Events (SSE)**: Server pushes updates to client (one-way).


---
## Microservices vs Monolith Decision

# Microservices vs Monolith Decision

## Monolith
- **Pros**: Simple deployment, easier debugging, shared memory/code, no network latency between calls.
- **Cons**: Harder to scale specific parts, tight coupling, long build times.

## Microservices
- **Pros**: Independent scaling, technology agnostic per service, fault isolation.
- **Cons**: Distributed system complexity (network failures, consistency), operational overhead, monitoring challenges.

## Rule of Thumb
Start with a **Modular Monolith**. Only split into microservices when you have a specific scaling problem or organizational need (independent teams) that justifies the complexity.


---
## Multi Tenancy Architecture

# Multi-Tenancy Architecture

## Overview
Serving multiple customers (tenants) from a single instance of the application.

## Procedure

### 1. Choosing an Isolation Level
Select based on compliance, budget, and performance needs.
- **Shared Database, Shared Schema**: Use a `tenant_id` column on all tables. (Cheapest, easiest to scale).
- **Shared Database, Separate Schema**: Use Postgres schemas or separate DBs on the same server.
- **Separate Database**: High isolation for enterprise clients.

### 2. Implementation: Middleware for Tenant Identification
Identify the tenant from the request (Subdomain, Header, or JWT claim).

```typescript
// Express Middleware
export const tenantContext = (req, res, next) => {
  const tenantId = req.headers['x-tenant-id'] || req.subdomains[0];
  if (!tenantId) return res.status(400).send('Tenant not identified');

  // Store in AsyncLocalStorage or attach to req
  req.tenantId = tenantId;
  next();
};
```

### 3. Implementation: Scoped Database Queries
Ensure all queries are automatically filtered by the current `tenant_id`.

```typescript
// Example using Prisma Middleware
prisma.$use(async (params, next) => {
  if (['User', 'Post', 'Order'].includes(params.model)) {
    if (params.action === 'findUnique' || params.action === 'findFirst') {
      params.action = 'findUnique' || params.action === 'findFirst';
      params.args.where['tenantId'] = currentTenantId();
    }
    if (params.action === 'findMany') {
      params.args.where = { ...params.args.where, tenantId: currentTenantId() };
    }
  }
  return next(params);
});
```

### 4. Handling Migrations
Ensure migrations run across all tenant schemas if using the "Schema per Tenant" approach.

```bash
# Pseudocode for running migrations across schemas
for schema in $(get_all_tenants); do
  DB_SCHEMA=$schema npm run migrate
done
```

## Constraints
- **Data Leakage**: The biggest risk in shared-schema multi-tenancy. Always use automated filters (RLS in Postgres or ORM middleware).
- **Noisy Neighbors**: One tenant's heavy usage shouldn't crash the app for others. Use rate limiting per tenant.
- **Global Data**: Decide how to handle shared data (e.g., a global `Country` list) that doesn't belong to any specific tenant.

## Expected Output
A system architecture that allows scaling to thousands of customers while keeping their data logically or physically separated.


---
## REST vs GraphQL Selection

# REST vs GraphQL Selection

## Comparison

| Feature | REST | GraphQL |
| :--- | :--- | :--- |
| **Data Fetching** | Fixed endpoints, potential over/under-fetching | Client specifies exact fields |
| **Caching** | HTTP caching is native and easy | Requires application-level caching (e.g., normalized cache) |
| **Versioning** | V1, V2 endpoints | Schema evolution (deprecation) |
| **Tooling** | Mature, simple (curl, browser) | Rich ecosystem (Apollo, Relay), requires introspection |
| **Complexity** | Lower setup complexity | Higher setup, schema maintenance |

## Recommendation
- **Use REST** for simple apps, public APIs, or when HTTP caching is critical.
- **Use GraphQL** for complex data graphs, mobile apps (bandwidth constrained), or rapid frontend iteration.


---
## Saga Pattern Distributed Transactions

# Skill: Saga Pattern for Distributed Transactions

## Purpose
To manage data consistency across multiple microservices without using two-phase commit, using a sequence of local transactions coordinated through events.

## When to Use
- When implementing distributed transactions across microservices
- When long-running transactions span multiple services
- When you need eventual consistency rather than immediate consistency
- When long-running transactions span multiple services
- When you need compensating transactions for rollback

## Procedure

### 1. Saga Pattern Foundation
Implement the basic saga pattern structure.

```python
from abc import ABC, abstractmethod
from typing import List, Any, Dict
import logging
from enum import Enum

class SagaStatus(Enum):
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    COMPENSATING = "compensating"
    COMPENSATED = "compensated"

class SagaStep(ABC):
    """Abstract base class for saga steps."""

    @abstractmethod
    async def execute(self, context: Dict[str, Any]) -> Dict[str, Any]:
        """Execute the step."""
        pass

    @abstractmethod
    async def compensate(self, context: Dict[str, Any]) -> Dict[str, Any]:
        """Compensate the step."""
        pass

class Saga:
    """Saga orchestrator for distributed transactions."""

    def __init__(self, name: str, steps: List[SagaStep]):
        self.name = name
        self.steps = steps
        self.status = SagaStatus.PENDING
        self.current_step = 0
        self.context = {}
        self.logger = logging.getLogger(f"Saga.{name}")

    async def execute(self, initial_context: Dict[str, Any] = None) -> Dict[str, Any]:
        """Execute the saga."""
        self.context = initial_context or {}
        self.status = SagaStatus.RUNNING
        self.logger.info(f"Starting saga: {self.name}")

        try:
            # Execute each step
            for i, step in enumerate(self.steps):
                self.current_step = i
                self.logger.info(f"Executing step {i + 1}/{len(self.steps)}: {step.__class__.__name__}")

                step_result = await step.execute(self.context)
                self.context.update(step_result)

            # All steps completed successfully
            self.status = SagaStatus.COMPLETED
            self.logger.info(f"Saga completed successfully: {self.name}")

            return self.context

        except Exception as e:
            self.logger.error(f"Saga failed at step {self.current_step}: {str(e)}")
            self.status = SagaStatus.FAILED

            # Start compensation
            await self._compensate()

            raise

    async def _compensate(self):
        """Compensate in reverse order"""
        self.status = SagaStatus.COMPENSATING
        self.logger.info(f"Starting compensation for saga: {self.name}")

        # Compensate in reverse order
        for i in range(self.current_step - 1, -1, -1):
            step = self.steps[i]
            self.logger.info(f"Compensating step {i + 1}: {step.__class__.__name__}")

            try:
                compensate_result = await step.compensate(self.context)
                self.context.update(compensate_result)
            except Exception as e:
                self.logger.error(f"Compensation failed at step {i}: {str(e)}")

        self.status = SagaStatus.COMPENSATED
        self.logger.info(f"Saga compensation completed: {self.name}")
```

### 2. Order Processing Saga Example
Implement a concrete saga for order processing.

```python
import httpx
from typing import Optional

class CreateOrderStep(SagaStep):
    """Create order step."""

    def __init__(self, order_data: Dict[str, Any]):
        self.order_data = order_data
        self.order_id: Optional[str] = None
        self.logger = logging.getLogger("CreateOrderStep")

    async def execute(self, context: Dict[str, Any]) -> Dict[str, Any]:
        """Create order step."""
        async with httpx.AsyncClient() as client:
            response = await client.post(
                "http://orders-service/api/orders",
                json=self.order_data
            )
            response.raise_for_status()
            order = response.json()

        self.order_id = order["id"]
        self.logger.info(f"Created order: {self.order_id}")

        return {"order_id": self.order_id, "order": order}

    async def compensate(self, context: Dict[str, Any]) -> Dict[str, Any]:
        """Cancel order step."""
        async with httpx.AsyncClient() as client:
            response = await client.delete(
                f"http://orders-service/api/orders/{self.order_id}"
            )
            response.raise_for_status()

        self.logger.info(f"Cancelled order: {self.order_id}")

        return {"order_cancelled": True}

class ReserveInventoryStep(SagaStep):
    """Reserve inventory step."""

    def __init__(self, items: List[Dict[str, Any]]):
        self.items = items
        self.reservation_id: Optional[str] = None
        self.logger = logging.getLogger("ReserveInventoryStep")

    async def execute(self, context: Dict[str, Any]) -> Dict[str, Any]:
        """Reserve inventory step."""
        async with httpx.AsyncClient() as client:
            response = await client.post(
                "http://inventory-service/api/reservations",
                json={
                    "order_id": self.order_id if hasattr(self, 'order_id') else context.get("order_id"),
                    **self.reservation_id
                }
            )
            response.raise_for_status()

        self.logger.info(f"Reserved inventory: {self.reservation_id}")

        return {"reservation_id": self.reservation_id}

    async def compensate(self, context: Dict[str, Any]) -> Dict[str, Any]:
        """Release inventory reservation."""
        if self.reservation_id:
            async with httpx.AsyncClient() as client:
                response = await client.delete(
                    f"http://inventory-service/api/reservations/{self.reservation_id}"
                )
                response.raise_for_status()

            self.logger.info(f"Released inventory: {self.reservation_id}")

        return {"inventory_released": True}

class ProcessPaymentStep(SagaStep):
    """Process payment step."""

    def __init__(self, payment_data: Dict[str, Any]):
        self.payment_data = payment_data
        self.payment_id: Optional[str] = None
        self.logger = logging.getLogger("ProcessPaymentStep")

    async def execute(self, context: Dict[str, Any]) -> Dict[str, Any]:
        """Process payment step."""
        async with httpx.AsyncClient() as client:
            response = await client.post(
                "http://payment-service/api/payments",
                json={
                    "order_id": self.order_id if hasattr(self, 'order_id') else context.get("order_id"),
                    **self.payment_data
                }
            )
            response.raise_for_status()
            payment = response.json()

        self.payment_id = payment["id"]
        self.logger.info(f"Processed payment: {self.payment_id}")

        return {"payment_id": self.payment_id}

    async def compensate(self, context: Dict[str, Any]) -> Dict[str, Any]:
        """Refund payment."""
        if self.payment_id:
            async with httpx.AsyncClient() as client:
                response = await client.delete(
                    f"http://payment-service/api/payments/{self.payment_id}/refund"
                )
                response.raise_for_status()

            self.logger.info(f"Refunded payment: {self.payment_id}")

        return {"payment_refunded": True}

class ConfirmOrderStep(SagaStep):
    """Confirm order step."""

    def __init__(self):
        self.logger = logging.getLogger("ConfirmOrderStep")

    async def execute(self, context: Dict[str, Any]) -> Dict[str, Any]:
        """Confirm order step."""
        return {"order_confirmed": True}

    async def compensate(self, context: Dict[str, Any]) -> Dict[str, Any]:
        """No compensation needed for confirmation."""
        return {}
```

### 3. Saga Orchestration
Implement saga orchestration and execution.

```python
class OrderProcessingSaga:
    """Order processing saga orchestrator."""

    def __init__(self, order_data: Dict[str, Any], items: List[Dict[str, Any]], payment_data: Dict[str, Any]):
        self.saga = Saga(
            name="OrderProcessing",
            steps=[
                CreateOrderStep(order_data),
                ReserveInventoryStep(items),
                ProcessPaymentStep(payment_data),
                ConfirmOrderStep()
            ]
        )
        self.logger = logging.getLogger("OrderProcessingSaga")

    async def process(self) -> Dict[str, Any]:
        """Process the order saga."""
        try:
            result = await self.saga.execute()
            self.logger.info("Order processing completed successfully")
            return {
                "status": "completed",
                "order_id": result.get("order_id"),
                "payment_id": result.get("payment_id"),
                "reservation_id": result.get("reservation_id")
            }

        except Exception as e:
            self.logger.error(f"Order processing failed: {str(e)}")
            return {
                "status": "failed",
                "error": str(e),
                "saga_status": self.saga.status.value
            }
```

# Usage
async def process_order():
    """Process an order using saga pattern."""
    order_data = {
        "customer_id": "customer-123",
        "shipping_address": "123 Main St",
        "total_amount": 99.99
    }

    items = [
        {"product_id": "product-1", "quantity": 2},
        {"product_id": "product-2", "quantity": 1}
    ]

    payment_data = {
        "method": "credit_card",
        "card_token": "tok_visa",
        "amount": 99.99
    }

    saga = OrderProcessingSaga(order_data, items, payment_data)
    result = await saga.process()
    return result

### 4. Saga Persistence
Implement saga persistence for recovery.

```python
from datetime import datetime
import json

class SagaRepository:
    """Repository for saga persistence."""

    def __init__(self, db_connection):
        self.db = db_connection
        self.logger = logging.getLogger("SagaRepository")

    def save_saga(self, saga: Saga) -> str:
        """Save saga state."""
        saga_data = {
            "name": saga.name,
            "status": saga.status.value,
            "current_step": saga.current_step,
            "context": json.dumps(saga.context),
            "created_at": datetime.utcnow().isoformat(),
            "updated_at": datetime.utcnow().isoformat()
        }

        # In real implementation, save to database
        # saga_id = await self.db.sagas.insert_one(saga_data)
        saga_id = f"saga-{datetime.utcnow().timestamp()}"

        self.logger.info(f"Saved saga: {saga_id}")
        return saga_id

    def update_saga(self, saga_id: str, saga: Saga):
        """Update saga state."""
        saga_data = {
            "status": saga.status.value,
            "current_step": saga.current_step,
            "context": json.dumps(saga.context),
            "created_at": datetime.utcnow().isoformat(),
            "updated_at": datetime.utcnow().isoformat()
        }

        # In real implementation, update in database
        # saga_id = await self.db.sagas.update_one({"_id": saga_id})
        saga_id = f"saga-{datetime.utcnow().timestamp()}"

        self.logger.info(f"Updated saga: {saga_id}")

    def get_saga(self, saga_id: str) -> Optional[Dict[str, Any]]:
        """Get saga state."""
        # In real implementation, retrieve from database
        # saga_id = await self.db.sagas.find_one({"_id": saga_id})
        return None

    def get_pending_sagas(self) -> List[Dict[str, Any]]:
        """Get all pending sagas for recovery."""
        # In real implementation, query database
        # pending_sagas = await self.db.sagas.find({"status": {"$in": ["running", "failed"]}})
        return []

class SagaRecoveryService:
    """Service for recovering failed sagas."""

    def __init__(self, repository: SagaRepository):
        self.repository = repository
        self.logger = logging.getLogger("SagaRecoveryService")

    async def recover_sagas(self):
        """Recover failed or pending sagas."""
        pending_sagas = await self.repository.get_pending_sagas()

        for saga_data in pending_sagas:
            saga_id = saga_data["_id"]
            self.logger.info(f"Recovering saga: {saga_id}")

            try:
                # Reconstruct saga from saved state
                saga = self._reconstruct_saga(saga_data)

                # Continue execution
                await saga.execute(json.loads(saga_data["context"]))

            except Exception as e:
                self.logger.error(f"Failed to recover saga {saga_id}: {str(e)}")

    def _reconstruct_saga(self, saga_data: Dict[str, Any]) -> Dict[str, Any]:
        """Reconstruct saga from saved state."""
        # In real implementation, retrieve from database
        # saga_id = await self.db.sagas.find_one({"_id": saga_id})
        return None

```

### 5. Event-Driven Saga Choreography
Implement choreography-based saga using events.

```python
from fastapi import BackgroundTasks
from typing import Callable

class SagaChoreography:
    """Choreography-based saga using events."""

    def __init__(self, event_bus):
        self.event_bus = event_bus
        self.logger = logging.getLogger("SagaChoreography")

        # Setup event handlers
        self._setup_event_handlers()

    def _setup_event_handlers(self):
        """Setup event handlers for saga choreography."""

        @self.event_bus.subscribe("OrderCreated")
        async def on_order_created(event: Dict[str, Any]):
            """Handle order created event."""
            self.logger.info(f"Order created: {event['order_id']}")

            # Trigger inventory reservation
            await self.event_bus.publish("ReserveInventory", {
                "order_id": event["order_id"],
                "items": event["items"]
            })

        @self.event_bus.subscribe("InventoryReserved")
        async def on_inventory_reserved(event: Dict[str, Any]):
            """Handle inventory reserved event."""
            self.logger.info(f"Inventory reserved: {event['reservation_id']}")

            # Trigger payment processing
            await self.event_bus.publish("ProcessPayment", {
                "order_id": event["order_id"],
                "items": event["items"]
            })

        @self.event_bus.subscribe("PaymentProcessed")
        async def on_payment_processed(event: Dict[str, Any]):
            """Handle payment processed event."""
            self.logger.info(f"Payment processed: {event['payment_id']}")

        @self.event_bus.subscribe("PaymentFailed")
        async def on_payment_failed(event: Dict[str, Any]):
            """Handle payment failed event."""
            self.logger.error(f"Payment failed: {event['error']}")

            # Trigger compensation
            await self.event_bus.publish("ReleaseInventory", {
                "reservation_id": event["reservation_id"]
            })

            await self.event_bus.publish("CancelOrder", {
                "order_id": event["order_id"]
            })

        @self.event_bus.subscribe("OrderConfirmed")
        async def on_order_confirmed(event: Dict[str, Any]):
            """Handle order confirmed event."""
            self.logger.info(f"Order confirmed: {event['order_id']}")

class EventBus:
    """Simple event bus for saga choreography."""

    def __init__(self):
        self.subscribers: Dict[str, List[Callable]] = {}
        self.logger = logging.getLogger("EventBus")

    def subscribe(self, event_type: str) -> Callable:
        """Decorator for subscribing to events."""
        def decorator(func: Callable):
            if event_type not in self.subscribers:
                self.subscribers[event_type] = []
            self.subscribers[event_type].append(func)
            return func
        return decorator

    async def publish(self, event_type: str, event_data: Dict[str, Any]):
        """Publish event to subscribers."""
        if event_type in self.subscribers:
            self.logger.info(f"Publishing event: {event_type}")

            for handler in self.subscribers[event_type]:
                try:
                    await handler(event_data)
                except Exception as e:
                    self.logger.error(f"Error handling event {event_type}: {str(e)}")

# Usage
event_bus = EventBus()
saga_choreography = SagaChoreography(event_bus)

# Start saga by publishing initial event
await event_bus.publish("CreateOrder", {
    "customer_id": "customer-123",
    "items": [{"product_id": "product-1", "quantity": 2},
              {"product_id": "product-2", "quantity": 1}]
})
```

## Constraints
- **Eventual Consistency**: Sagas provide eventual consistency, not immediate consistency
- **Complexity**: Compensation logic can be complex and error-prone
- **Timing**: Long-running sagas may hold resources for extended periods
- **Monitoring**: Requires comprehensive monitoring and logging
- **Testing**: Testing saga flows can be challenging
- **Scalability**: Event choreography can become complex with many services

## Expected Output
A robust saga pattern implementation that manages distributed transactions across microservices with proper compensation, persistence, and recovery mechanisms.


---
## Scaling Strategies Horizontal vs Vertical

# Scaling Strategies (Horizontal vs Vertical)

## Vertical Scaling (Scale Up)
- **Action**: Add more CPU/RAM to the existing server.
- **Pros**: Simple, no code changes.
- **Cons**: Hardware limits, downtime to upgrade, single point of failure.

## Horizontal Scaling (Scale Out)
- **Action**: Add more servers (nodes) behind a load balancer.
- **Pros**: Unlimited theoretical scale, redundancy/high availability.
- **Cons**: Complexity (statelessness required, distributed data consistency), cost overhead.

## Strategy
Design for **Horizontal Scaling** (stateless apps) from the start, but **Vertically Scale** the database until it becomes a bottleneck, then shard or replicate.


---
## Serverless Architecture Considerations

# Serverless Architecture Considerations

## Overview
Running code (Functions as a Service) without managing servers (e.g., AWS Lambda, Vercel Functions).

## Pros
- **Cost**: Pay per execution.
- **Scaling**: Auto-scales to zero and up.
- **Ops**: minimal infrastructure management.

## Cons
- **Cold Starts**: Latency on first request.
- **Stateless**: Database connections need management (e.g., connection pooling like AWS RDS Proxy).
- **Limits**: Execution time and memory limits.
- **Vendor Lock-in**: Harder to move to another provider.


---
## SSR vs CSR Decision Matrix

# SSR vs CSR Decision Matrix

## Concepts
- **CSR (Client-Side Rendering)**: Browser downloads JS bundle and renders UI (e.g., CRA).
- **SSR (Server-Side Rendering)**: Server renders HTML and sends to browser (e.g., Next.js).
- **SSG (Static Site Generation)**: HTML generated at build time.

## Decision Factors
- **SEO**: SSR/SSG is better for crawlers.
- **Initial Load**: SSR is faster (First Contentful Paint).
- **Interactivity**: CSR can be faster after initial load.
- **Cost**: SSR requires running a Node server (computational cost).

## Verdict
- **Public Marketing Site/Blog**: SSG.
- **Dashboard/SaaS App**: CSR is often sufficient.
- **E-commerce/Social Network**: SSR for SEO and performance.


---
## Stack Selection Criteria

# Stack Selection Criteria

## Overview
Choosing the right technology stack is a critical early decision.

## Factors to Consider
1. **Team Expertise**: What does the team already know?
2. **Project Requirements**: Real-time? High traffic? Mobile?
3. **Ecosystem & Community**: Library availability, support, hiring pool.
4. **Performance**: Speed, scalability, resource usage.
5. **Time to Market**: Rapid prototyping vs. long-term stability.

## Decision Matrix
Create a weighted matrix to score options against these factors.
