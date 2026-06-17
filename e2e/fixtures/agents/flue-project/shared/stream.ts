export type QueuedEvent = Record<string, unknown>;

type Waiter = {
  resolve: (value: IteratorResult<QueuedEvent>) => void;
  reject: (error: unknown) => void;
};

export class SimpleAssistantMessageStream implements AsyncIterable<QueuedEvent> {
  private readonly queue: QueuedEvent[] = [];
  private readonly waiters: Waiter[] = [];
  private finalMessage: Record<string, unknown> | undefined;
  private finalError: unknown;
  private closed = false;

  push(event: QueuedEvent) {
    const waiter = this.waiters.shift();
    if (waiter) {
      waiter.resolve({ value: event, done: false });
      return;
    }
    this.queue.push(event);
  }

  end(message: Record<string, unknown>) {
    this.finalMessage = message;
    this.closed = true;
    this.flushWaiters();
  }

  fail(error: unknown) {
    this.finalError = error;
    this.closed = true;
    this.flushWaiters();
  }

  async result() {
    for await (const _event of this) {
      // Drain the stream.
    }
    if (this.finalError) throw this.finalError;
    return this.finalMessage;
  }

  [Symbol.asyncIterator](): AsyncIterator<QueuedEvent> {
    return {
      next: () => this.next(),
    };
  }

  private next(): Promise<IteratorResult<QueuedEvent>> {
    const event = this.queue.shift();
    if (event) return Promise.resolve({ value: event, done: false });
    if (this.closed) {
      if (this.finalError) return Promise.reject(this.finalError);
      return Promise.resolve({ value: undefined, done: true });
    }
    return new Promise((resolve, reject) => {
      this.waiters.push({ resolve, reject });
    });
  }

  private flushWaiters() {
    for (const waiter of this.waiters.splice(0)) {
      if (this.finalError) {
        waiter.reject(this.finalError);
        continue;
      }
      waiter.resolve({ value: undefined, done: true });
    }
  }
}
