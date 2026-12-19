export class RuntimeMcpError extends Error {
  constructor(status, detail, code = "mcp_error") {
    super(detail);
    this.name = "RuntimeMcpError";
    this.status = status;
    this.code = code;
  }
}

function cleanSchema(value) {
  if (!value || typeof value !== "object" || Array.isArray(value)) return { type: "object", properties: {} };
  return value;
}

function cleanScopes(value) {
  const scopes = Array.isArray(value) ? value : [value || "read"];
  const allowed = scopes.map((scope) => String(scope || "").trim()).filter((scope) => ["read", "write"].includes(scope));
  return [...new Set(allowed.length ? allowed : ["read"])];
}

function isAdmin(principal) {
  return String(principal?.role || "").toLowerCase() === "admin";
}

function hasWritePermission(principal) {
  if (isAdmin(principal)) return true;
  const permissions = Array.isArray(principal?.permissions) ? principal.permissions : [];
  return permissions.some((permission) => ["mcp:write", "runtime:write", "tools:write"].includes(String(permission)));
}

export class RuntimeMcpRegistry {
  constructor({ tools = [] } = {}) {
    this.tools = new Map();
    for (const tool of tools) this.register(tool);
  }

  register(tool) {
    if (!tool || typeof tool !== "object") throw new TypeError("MCP tool metadata must be an object");
    const name = String(tool.name || "").trim();
    if (!/^[A-Za-z0-9_.:-]{1,160}$/.test(name)) throw new TypeError("invalid MCP tool name");
    if (typeof tool.handler !== "function") throw new TypeError("MCP tool handler must be a function");
    if (this.tools.has(name)) throw new TypeError("MCP tool already registered");
    this.tools.set(name, {
      name,
      description: String(tool.description || ""),
      inputSchema: cleanSchema(tool.inputSchema),
      scopes: cleanScopes(tool.scopes),
      handler: tool.handler,
      fixture: Boolean(tool.fixture),
    });
    return this.metadata(name);
  }

  unregister(name) {
    return this.tools.delete(String(name || ""));
  }

  metadata(name) {
    const tool = this.tools.get(String(name || ""));
    if (!tool) return null;
    return {
      name: tool.name,
      description: tool.description,
      inputSchema: tool.inputSchema,
      scopes: [...tool.scopes],
      fixture: tool.fixture,
    };
  }

  list({ principal, scope = "read" } = {}) {
    const requested = String(scope || "read");
    return [...this.tools.values()]
      .filter((tool) => tool.scopes.includes(requested))
      .filter((tool) => requested !== "write" || hasWritePermission(principal))
      .map((tool) => this.metadata(tool.name));
  }

  _check(tool, principal, scope) {
    const requested = String(scope || "read");
    if (!["read", "write"].includes(requested)) throw new RuntimeMcpError(400, "invalid MCP scope", "invalid_scope");
    if (!tool.scopes.includes(requested)) throw new RuntimeMcpError(403, "MCP tool scope denied", "scope_denied");
    if (requested === "write" && !hasWritePermission(principal)) {
      throw new RuntimeMcpError(403, "MCP write scope requires administrator permission", "scope_denied");
    }
  }

  async call(name, argumentsValue = {}, { principal, scope = "read", context = {} } = {}) {
    const tool = this.tools.get(String(name || ""));
    if (!tool) throw new RuntimeMcpError(404, "MCP tool not found", "tool_not_found");
    this._check(tool, principal, scope);
    if (!argumentsValue || typeof argumentsValue !== "object" || Array.isArray(argumentsValue)) {
      throw new RuntimeMcpError(400, "MCP tool arguments must be an object", "invalid_arguments");
    }
    try {
      const result = await tool.handler(argumentsValue, {
        principal: principal || null,
        context: context && typeof context === "object" ? context : {},
        metadata: this.metadata(tool.name),
      });
      return { ok: true, tool: tool.name, result };
    } catch (error) {
      if (error instanceof RuntimeMcpError) throw error;
      throw new RuntimeMcpError(502, "MCP tool handler failed", "handler_error");
    }
  }
}

export function createRuntimeMcpRegistry(options = {}) {
  return options instanceof RuntimeMcpRegistry ? options : new RuntimeMcpRegistry(options);
}

export { hasWritePermission };
