// What terminal.html uses, with libghostty-vt's WebAssembly embedded (see ../README.md).
import wasmBytes from '../ghostty-vt.wasm';
import { FitAddon } from './addons/fit';
import { Ghostty } from './ghostty';
import { Terminal } from './terminal';

export { FitAddon, Terminal };
export const load = (): Promise<Ghostty> => Ghostty.fromBytes(wasmBytes);
