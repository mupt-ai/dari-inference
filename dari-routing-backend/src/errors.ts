export class HttpError extends Error {
  constructor(
    public readonly status: number,
    message: string,
    public readonly code = "invalid_request_error",
    public readonly param?: string
  ) {
    super(message);
  }
}

export function errorResponse(error: unknown): Response {
  const normalized = normalizeError(error);
  return Response.json(
    {
      error: {
        message: normalized.message,
        type: normalized.status >= 500 ? "server_error" : "invalid_request_error",
        code: normalized.code,
        ...(normalized.param ? { param: normalized.param } : {}),
      },
    },
    { status: normalized.status }
  );
}

export function normalizeError(error: unknown): {
  status: number;
  message: string;
  code: string;
  param?: string;
} {
  if (error instanceof HttpError) {
    return {
      status: error.status,
      message: error.message,
      code: error.code,
      param: error.param,
    };
  }
  if (error instanceof Error) {
    return { status: 500, message: error.message, code: "internal_error" };
  }
  return { status: 500, message: "Internal server error", code: "internal_error" };
}
