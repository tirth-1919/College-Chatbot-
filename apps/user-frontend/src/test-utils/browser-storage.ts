// Node's experimental Web Storage globals can shadow jsdom's implementation
// without providing storage unless --localstorage-file is supplied. Keep
// browser storage deterministic in Vitest workers.
class TestStorage implements Storage {
  private values = new Map<string, string>();
  get length() { return this.values.size; }
  clear() { this.values.clear(); }
  getItem(key: string) { return this.values.get(String(key)) ?? null; }
  key(index: number) { return Array.from(this.values.keys())[index] ?? null; }
  removeItem(key: string) { this.values.delete(String(key)); }
  setItem(key: string, value: string) { this.values.set(String(key), String(value)); }
}

Object.defineProperty(globalThis, "localStorage", { configurable: true, value: new TestStorage() });
Object.defineProperty(globalThis, "sessionStorage", { configurable: true, value: new TestStorage() });
