/**
 * InputHandler - Converts browser keyboard events to terminal input
 *
 * Handles:
 * - Keyboard event listening on a container element
 * - Mapping KeyboardEvent.code to USB HID Key codes
 * - Extracting modifier keys (Ctrl, Alt, Shift, Meta)
 * - Encoding keys using Ghostty's KeyEncoder
 * - Emitting data for Terminal to send to PTY
 *
 * Limitations:
 * - Captures all keyboard input (preventDefault on everything)
 */

import type { Ghostty } from './ghostty';
import type { KeyEncoder } from './ghostty';
import type { IKeyEvent } from './interfaces';
import { Key, KeyAction, KeyEncoderOption, Mods } from './types';

/**
 * Map KeyboardEvent.code values to USB HID Key enum values
 * Based on: https://developer.mozilla.org/en-US/docs/Web/API/KeyboardEvent/code
 */
const KEY_MAP: Record<string, Key> = {
  // Letters
  KeyA: Key.A,
  KeyB: Key.B,
  KeyC: Key.C,
  KeyD: Key.D,
  KeyE: Key.E,
  KeyF: Key.F,
  KeyG: Key.G,
  KeyH: Key.H,
  KeyI: Key.I,
  KeyJ: Key.J,
  KeyK: Key.K,
  KeyL: Key.L,
  KeyM: Key.M,
  KeyN: Key.N,
  KeyO: Key.O,
  KeyP: Key.P,
  KeyQ: Key.Q,
  KeyR: Key.R,
  KeyS: Key.S,
  KeyT: Key.T,
  KeyU: Key.U,
  KeyV: Key.V,
  KeyW: Key.W,
  KeyX: Key.X,
  KeyY: Key.Y,
  KeyZ: Key.Z,

  // Numbers
  Digit1: Key.ONE,
  Digit2: Key.TWO,
  Digit3: Key.THREE,
  Digit4: Key.FOUR,
  Digit5: Key.FIVE,
  Digit6: Key.SIX,
  Digit7: Key.SEVEN,
  Digit8: Key.EIGHT,
  Digit9: Key.NINE,
  Digit0: Key.ZERO,

  // Special keys
  Enter: Key.ENTER,
  Escape: Key.ESCAPE,
  Backspace: Key.BACKSPACE,
  Tab: Key.TAB,
  Space: Key.SPACE,

  // Punctuation
  Minus: Key.MINUS,
  Equal: Key.EQUAL,
  BracketLeft: Key.BRACKET_LEFT,
  BracketRight: Key.BRACKET_RIGHT,
  Backslash: Key.BACKSLASH,
  Semicolon: Key.SEMICOLON,
  Quote: Key.QUOTE,
  Backquote: Key.GRAVE,
  Comma: Key.COMMA,
  Period: Key.PERIOD,
  Slash: Key.SLASH,

  // Function keys
  CapsLock: Key.CAPS_LOCK,
  F1: Key.F1,
  F2: Key.F2,
  F3: Key.F3,
  F4: Key.F4,
  F5: Key.F5,
  F6: Key.F6,
  F7: Key.F7,
  F8: Key.F8,
  F9: Key.F9,
  F10: Key.F10,
  F11: Key.F11,
  F12: Key.F12,

  // Special function keys
  PrintScreen: Key.PRINT_SCREEN,
  ScrollLock: Key.SCROLL_LOCK,
  Pause: Key.PAUSE,
  Insert: Key.INSERT,
  Home: Key.HOME,
  PageUp: Key.PAGE_UP,
  Delete: Key.DELETE,
  End: Key.END,
  PageDown: Key.PAGE_DOWN,

  // Arrow keys
  ArrowRight: Key.RIGHT,
  ArrowLeft: Key.LEFT,
  ArrowDown: Key.DOWN,
  ArrowUp: Key.UP,

  // Keypad
  NumLock: Key.NUM_LOCK,
  NumpadDivide: Key.KP_DIVIDE,
  NumpadMultiply: Key.KP_MULTIPLY,
  NumpadSubtract: Key.KP_MINUS,
  NumpadAdd: Key.KP_PLUS,
  NumpadEnter: Key.KP_ENTER,
  Numpad1: Key.KP_1,
  Numpad2: Key.KP_2,
  Numpad3: Key.KP_3,
  Numpad4: Key.KP_4,
  Numpad5: Key.KP_5,
  Numpad6: Key.KP_6,
  Numpad7: Key.KP_7,
  Numpad8: Key.KP_8,
  Numpad9: Key.KP_9,
  Numpad0: Key.KP_0,
  NumpadDecimal: Key.KP_PERIOD,

  // International
  IntlBackslash: Key.INTL_BACKSLASH,
  ContextMenu: Key.CONTEXT_MENU,

  // Additional function keys
  F13: Key.F13,
  F14: Key.F14,
  F15: Key.F15,
  F16: Key.F16,
  F17: Key.F17,
  F18: Key.F18,
  F19: Key.F19,
  F20: Key.F20,
  F21: Key.F21,
  F22: Key.F22,
  F23: Key.F23,
  F24: Key.F24,
};

/**
 * InputHandler class
 * Attaches keyboard event listeners to a container and converts
 * keyboard events to terminal input data
 */
/**
 * Mouse tracking configuration
 */
export interface MouseTrackingConfig {
  /** Check if any mouse tracking mode is enabled */
  hasMouseTracking: () => boolean;
  /** Check if SGR extended mouse mode is enabled (mode 1006) */
  hasSgrMouseMode: () => boolean;
  /** Get cell dimensions for pixel to cell conversion */
  getCellDimensions: () => { width: number; height: number };
  /** Get canvas/container offset for accurate position calculation */
  getCanvasOffset: () => { left: number; top: number };
  /** Grid size, so a pointer outside the terminal reports the nearest cell */
  getGridSize: () => { cols: number; rows: number };
}

export class InputHandler {
  private encoder: KeyEncoder;
  private container: HTMLElement;
  private inputElement?: HTMLElement;
  private onDataCallback: (data: string) => void;
  private onKeyCallback?: (keyEvent: IKeyEvent) => void;
  private customKeyEventHandler?: (event: KeyboardEvent) => boolean;
  private getModeCallback?: (mode: number) => boolean;
  private onCopyCallback?: () => boolean;
  private mouseConfig?: MouseTrackingConfig;
  private keydownListener: ((e: KeyboardEvent) => void) | null = null;
  private keypressListener: ((e: KeyboardEvent) => void) | null = null;
  private pasteListener: ((e: ClipboardEvent) => void) | null = null;
  private beforeInputListener: ((e: InputEvent) => void) | null = null;
  private containerBeforeInputListener: ((e: InputEvent) => void) | null = null;
  private compositionStartListener: ((e: CompositionEvent) => void) | null = null;
  private compositionUpdateListener: ((e: CompositionEvent) => void) | null = null;
  private compositionEndListener: ((e: CompositionEvent) => void) | null = null;
  private mousedownListener: ((e: MouseEvent) => void) | null = null;
  private mousemoveListener: ((e: MouseEvent) => void) | null = null;
  private isComposing = false;
  private isDisposed = false;
  /**
   * On macOS, whether Option acts as Meta (ESC prefix) instead of composing a
   * character (Option+A types 'å'). Elsewhere Alt always acts as Meta.
   */
  macOptionIsMeta = false;

  /** The libghostty-vt terminal whose keyboard modes decide how keys are encoded. */
  terminal?: () => { nativeHandle: number; kittyKeyboardFlags(): number } | undefined;

  /** Ghostty's encoding of a key under the program's keyboard modes, or '' to use the legacy table. */
  private encodeForTerminalModes(key: Key, mods: Mods, event: KeyboardEvent): string {
    const terminal = this.terminal?.();
    if (!terminal) return '';
    const kitty = terminal.kittyKeyboardFlags() !== 0;
    const cursorKeys = (key === Key.HOME || key === Key.END) && (this.getModeCallback?.(1) ?? false);
    if (!kitty && !cursorKeys) return '';
    this.encoder.syncFromTerminal(terminal.nativeHandle);
    this.encoder.setOption(KeyEncoderOption.ALT_ESC_PREFIX, true);
    const base = baseCharacter(event.code);
    const utf8 =
      event.key.length === 1 && event.key.charCodeAt(0) < 128 ? event.key.toLowerCase() : event.altKey ? base : undefined;
    try {
      const encoded = this.encoder.encode({
        action: KeyAction.PRESS,
        key,
        mods,
        utf8,
        unshiftedCodepoint: base?.codePointAt(0),
      });
      return new TextDecoder().decode(encoded);
    } catch {
      return '';
    }
  }
  private readonly isMac =
    typeof navigator !== 'undefined' && /Mac|iPhone|iPad/.test(navigator.platform ?? '');
  private mouseButtonsPressed = 0; // Terminal buttons held: bit 0 left, bit 1 middle, bit 2 right
  // While a reported button is held, the drag is followed on the whole document, so a release
  // outside the terminal still reaches the program (tmux would otherwise keep dragging).
  private dragListening = false;
  private readonly dragMoveListener = (e: MouseEvent) => this.handleMouseMove(e, true);
  private readonly dragUpListener = (e: MouseEvent) => this.handleMouseUp(e);
  private readonly blurListener = () => this.releaseAllButtons(null);
  private wheelRemainder = 0;
  private lastMouseCell: { col: number; row: number } | null = null; // fraction of a line left over from earlier wheel events
  private lastKeyDownData: string | null = null;
  private lastKeyDownTime = 0;
  private lastPasteData: string | null = null;
  private lastPasteTime = 0;
  private lastPasteSource: 'paste' | 'beforeinput' | null = null;
  private lastCompositionData: string | null = null;
  private lastCompositionTime = 0;
  private lastBeforeInputData: string | null = null;
  private lastBeforeInputTime = 0;
  private static readonly BEFORE_INPUT_IGNORE_MS = 100;

  /**
   * Create a new InputHandler
   * @param ghostty - Ghostty instance (for creating KeyEncoder)
   * @param container - DOM element to attach listeners to
   * @param onData - Callback for terminal data (escape sequences to send to PTY)
   * @param onBell - Callback for bell/beep event
   * @param onKey - Optional callback for raw key events
   * @param customKeyEventHandler - Optional custom key event handler
   * @param getMode - Optional callback to query terminal mode state (for application cursor mode)
   * @param onCopy - Optional callback to handle copy (Cmd+C/Ctrl+C with selection)
   * @param inputElement - Optional input element for beforeinput events
   * @param mouseConfig - Optional mouse tracking configuration
   */
  constructor(
    ghostty: Ghostty,
    container: HTMLElement,
    onData: (data: string) => void,
    _onBell: () => void,
    onKey?: (keyEvent: IKeyEvent) => void,
    customKeyEventHandler?: (event: KeyboardEvent) => boolean,
    getMode?: (mode: number) => boolean,
    onCopy?: () => boolean,
    inputElement?: HTMLElement,
    mouseConfig?: MouseTrackingConfig
  ) {
    this.encoder = ghostty.createKeyEncoder();
    this.encoder.setOption(KeyEncoderOption.ALT_ESC_PREFIX, true);
    this.container = container;
    this.inputElement = inputElement;
    this.onDataCallback = onData;
    this.onKeyCallback = onKey;
    this.customKeyEventHandler = customKeyEventHandler;
    this.getModeCallback = getMode;
    this.onCopyCallback = onCopy;
    this.mouseConfig = mouseConfig;

    // Attach event listeners
    this.attach();
  }

  /**
   * Set custom key event handler (for runtime updates)
   */
  setCustomKeyEventHandler(handler: (event: KeyboardEvent) => boolean): void {
    this.customKeyEventHandler = handler;
  }

  /**
   * Attach keyboard event listeners to container
   */
  private attach(): void {
    // Make container focusable so it can receive keyboard events (browser only)
    if (
      typeof this.container.hasAttribute === 'function' &&
      typeof this.container.setAttribute === 'function'
    ) {
      if (!this.container.hasAttribute('tabindex')) {
        this.container.setAttribute('tabindex', '0');
      }

      // Add visual focus indication (only if style exists - for browser environments)
      if (this.container.style) {
        this.container.style.outline = 'none'; // Remove default outline
      }
    }

    this.keydownListener = this.handleKeyDown.bind(this);
    this.container.addEventListener('keydown', this.keydownListener);

    this.pasteListener = this.handlePaste.bind(this);
    this.container.addEventListener('paste', this.pasteListener);
    if (this.inputElement && this.inputElement !== this.container) {
      this.inputElement.addEventListener('paste', this.pasteListener);
    }

    if (this.inputElement) {
      this.beforeInputListener = this.handleBeforeInput.bind(this);
      this.inputElement.addEventListener('beforeinput', this.beforeInputListener);
    }

    if (this.inputElement !== this.container) {
      this.containerBeforeInputListener = (event: InputEvent) => {
        if (event.target === this.container) this.handleBeforeInput(event);
      };
      this.container.addEventListener('beforeinput', this.containerBeforeInputListener);
    }

    this.compositionStartListener = this.handleCompositionStart.bind(this);
    this.container.addEventListener('compositionstart', this.compositionStartListener);

    this.compositionUpdateListener = this.handleCompositionUpdate.bind(this);
    this.container.addEventListener('compositionupdate', this.compositionUpdateListener);

    this.compositionEndListener = this.handleCompositionEnd.bind(this);
    this.container.addEventListener('compositionend', this.compositionEndListener);

    // Mouse event listeners (for terminal mouse tracking)
    this.mousedownListener = this.handleMouseDown.bind(this);
    this.container.addEventListener('mousedown', this.mousedownListener);

    this.mousemoveListener = (e: MouseEvent) => this.handleMouseMove(e, false);
    this.container.addEventListener('mousemove', this.mousemoveListener);
  }

  /**
   * Map KeyboardEvent.code to USB HID Key enum value
   * @param code - KeyboardEvent.code value
   * @returns Key enum value or null if unmapped
   */
  private mapKeyCode(code: string): Key | null {
    return KEY_MAP[code] ?? null;
  }

  /**
   * Extract modifier flags from KeyboardEvent
   * @param event - KeyboardEvent
   * @returns Mods flags
   */
  private extractModifiers(event: KeyboardEvent): Mods {
    let mods = Mods.NONE;

    if (event.shiftKey) mods |= Mods.SHIFT;
    if (event.ctrlKey) mods |= Mods.CTRL;
    if (event.altKey) mods |= Mods.ALT;
    if (event.metaKey) mods |= Mods.SUPER;

    // Note: CapsLock and NumLock are not in KeyboardEvent modifiers
    // They would need to be tracked separately if needed
    // For now, we don't set CAPSLOCK or NUMLOCK flags

    return mods;
  }

  /** macOS Option without Ctrl or Cmd composes a character unless Option is Meta. */
  private optionComposes(event: KeyboardEvent): boolean {
    return (
      this.isMac &&
      !this.macOptionIsMeta &&
      event.altKey &&
      !event.ctrlKey &&
      !event.metaKey &&
      event.key.length === 1
    );
  }

  /**
   * Check if this is a printable character with no special modifiers
   * @param event - KeyboardEvent
   * @returns true if printable character
   */
  private isPrintableCharacter(event: KeyboardEvent): boolean {
    // If Ctrl, Alt, or Meta (Cmd on Mac) is pressed, it's not a simple printable character
    // Exception: AltGr (Ctrl+Alt on some keyboards) can produce printable characters
    if (event.ctrlKey && !event.altKey) return false;
    if (event.altKey && !event.ctrlKey) return false;
    if (event.metaKey) return false; // Cmd key on Mac

    // If key produces a single printable character
    return event.key.length === 1;
  }

  /**
   * Handle keydown event
   * @param event - KeyboardEvent
   */
  private handleKeyDown(event: KeyboardEvent): void {
    if (this.isDisposed) return;

    // Ignore keydown events during composition
    // Note: Some browsers send keyCode 229 for all keys during composition
    if (this.isComposing || event.isComposing || event.keyCode === 229) {
      return;
    }

    // Emit onKey event first (before any processing)
    if (this.onKeyCallback) {
      this.onKeyCallback({ key: event.key, domEvent: event });
    }

    // Check custom key event handler
    if (this.customKeyEventHandler) {
      const handled = this.customKeyEventHandler(event);
      if (handled) {
        // Custom handler consumed the event
        event.preventDefault();
        return;
      }
    }

    // Cmd+V pastes through the browser's paste event; Ctrl+V reaches the
    // program as ^V, as in xterm.js.
    if (event.metaKey && event.code === 'KeyV') {
      // Let the browser's native paste event fire
      return;
    }

    // Handle Cmd+C for copy (on Mac, Cmd+C should copy, not send interrupt)
    // Note: Ctrl+C on all platforms sends interrupt signal (0x03)
    if (event.metaKey && event.code === 'KeyC') {
      // Try to copy selection via callback
      // If there's a selection and copy succeeds, prevent default
      // If no selection, let it fall through (browser may have other text selected)
      if (this.onCopyCallback && this.onCopyCallback()) {
        event.preventDefault();
      }
      return;
    }

    if (this.optionComposes(event)) {
      event.preventDefault();
      this.onDataCallback(event.key);
      this.recordKeyDownData(event.key);
      return;
    }

    // For printable characters without modifiers, send the character directly
    // This handles: a-z, A-Z (with shift), 0-9, punctuation, etc.
    if (this.isPrintableCharacter(event)) {
      event.preventDefault();
      this.onDataCallback(event.key);
      this.recordKeyDownData(event.key);
      return;
    }

    // Map the physical key code
    const key = this.mapKeyCode(event.code);
    if (key === null) {
      // Unknown key - ignore it
      return;
    }

    // Extract modifiers
    const mods = this.extractModifiers(event);

    const moded = this.encodeForTerminalModes(key, mods, event);
    if (moded) {
      event.preventDefault();
      event.stopPropagation();
      this.onDataCallback(moded);
      this.recordKeyDownData(moded);
      return;
    }

    // Handle simple special keys that produce standard sequences
    if (mods === Mods.NONE || mods === Mods.SHIFT) {
      let simpleOutput: string | null = null;

      switch (key) {
        case Key.ENTER:
          simpleOutput = '\r'; // Carriage return
          break;
        case Key.TAB:
          if (mods === Mods.SHIFT) {
            simpleOutput = '\x1b[Z'; // Backtab
          } else {
            simpleOutput = '\t'; // Tab
          }
          break;
        case Key.BACKSPACE:
          simpleOutput = '\x7F'; // DEL (most terminals use 0x7F for backspace)
          break;
        case Key.ESCAPE:
          simpleOutput = '\x1B'; // ESC
          break;
        // Arrow keys are handled by the encoder (respects application cursor mode)
        // Navigation keys
        case Key.HOME:
          simpleOutput = '\x1B[H';
          break;
        case Key.END:
          simpleOutput = '\x1B[F';
          break;
        case Key.INSERT:
          simpleOutput = '\x1B[2~';
          break;
        case Key.DELETE:
          simpleOutput = '\x1B[3~';
          break;
        case Key.PAGE_UP:
          simpleOutput = '\x1B[5~';
          break;
        case Key.PAGE_DOWN:
          simpleOutput = '\x1B[6~';
          break;
        // Function keys
        case Key.F1:
          simpleOutput = '\x1BOP';
          break;
        case Key.F2:
          simpleOutput = '\x1BOQ';
          break;
        case Key.F3:
          simpleOutput = '\x1BOR';
          break;
        case Key.F4:
          simpleOutput = '\x1BOS';
          break;
        case Key.F5:
          simpleOutput = '\x1B[15~';
          break;
        case Key.F6:
          simpleOutput = '\x1B[17~';
          break;
        case Key.F7:
          simpleOutput = '\x1B[18~';
          break;
        case Key.F8:
          simpleOutput = '\x1B[19~';
          break;
        case Key.F9:
          simpleOutput = '\x1B[20~';
          break;
        case Key.F10:
          simpleOutput = '\x1B[21~';
          break;
        case Key.F11:
          simpleOutput = '\x1B[23~';
          break;
        case Key.F12:
          simpleOutput = '\x1B[24~';
          break;
      }

      if (simpleOutput !== null) {
        event.preventDefault();
        this.onDataCallback(simpleOutput);
        this.recordKeyDownData(simpleOutput);
        return;
      }
    }

    // Determine action (we only care about PRESS for now, not RELEASE or REPEAT)
    const action = KeyAction.PRESS;

    // For non-printable keys or keys with modifiers, encode using Ghostty
    try {
      // Sync encoder options with terminal mode state
      // Mode 1 (DECCKM) controls whether arrow keys send CSI or SS3 sequences
      if (this.getModeCallback) {
        const appCursorMode = this.getModeCallback(1);
        this.encoder.setOption(KeyEncoderOption.CURSOR_KEY_APPLICATION, appCursorMode);
      }

      // For printable keys, even with modifiers, pass the base character
      // This helps the encoder produce correct control sequences (e.g., Ctrl+A = 0x01)
      // For special keys (Enter, Arrow keys, etc.), don't pass utf8
      const utf8 =
        event.key.length === 1 && event.key.charCodeAt(0) < 128
          ? event.key.toLowerCase() // Use lowercase for consistency
          : event.altKey
            ? baseCharacter(event.code)
            : undefined;

      const encoded = this.encoder.encode({
        action,
        key,
        mods,
        utf8,
      });

      // Convert Uint8Array to string
      const decoder = new TextDecoder();
      const data = decoder.decode(encoded);

      // Prevent default browser behavior
      event.preventDefault();
      event.stopPropagation();

      // Emit the data
      if (data.length > 0) {
        this.onDataCallback(data);
        this.recordKeyDownData(data);
      }
    } catch (error) {
      // Encoding failed - log but don't crash
      console.warn('Failed to encode key:', event.code, error);
    }
  }

  /**
   * Handle paste event from clipboard
   * @param event - ClipboardEvent
   */
  private handlePaste(event: ClipboardEvent): void {
    if (this.isDisposed) return;

    // Prevent default paste behavior
    event.preventDefault();
    event.stopPropagation();

    // Get clipboard data
    const clipboardData = event.clipboardData;
    if (!clipboardData) {
      console.warn('No clipboard data available');
      return;
    }

    // Get text from clipboard
    const text = clipboardData.getData('text/plain');
    if (!text) {
      console.warn('No text in clipboard');
      return;
    }

    if (this.shouldIgnorePasteEvent(text, 'paste')) {
      return;
    }

    this.emitPasteData(text);
    this.recordPasteData(text, 'paste');
  }

  /**
   * Handle beforeinput event (mobile/IME input)
   * @param event - InputEvent
   */
  private handleBeforeInput(event: InputEvent): void {
    if (this.isDisposed) return;

    if (this.isComposing || event.isComposing) {
      return;
    }

    const inputType = event.inputType;
    const data = event.data ?? '';
    let output: string | null = null;

    switch (inputType) {
      case 'insertText':
      case 'insertReplacementText':
        output = data.length > 0 ? data.replace(/\n/g, '\r') : null;
        break;
      case 'insertLineBreak':
      case 'insertParagraph':
        output = '\r';
        break;
      case 'deleteContentBackward':
        output = '\x7F';
        break;
      case 'deleteContentForward':
        output = '\x1B[3~';
        break;
      case 'insertFromPaste':
        if (!data) {
          return;
        }
        if (this.shouldIgnorePasteEvent(data, 'beforeinput')) {
          event.preventDefault();
          event.stopPropagation();
          return;
        }
        event.preventDefault();
        event.stopPropagation();
        this.emitPasteData(data);
        this.recordPasteData(data, 'beforeinput');
        return;
      default:
        return;
    }

    if (!output) {
      return;
    }

    if (this.shouldIgnoreBeforeInput(output)) {
      event.preventDefault();
      event.stopPropagation();
      return;
    }

    if (data && this.shouldIgnoreBeforeInputFromComposition(data)) {
      event.preventDefault();
      event.stopPropagation();
      return;
    }

    event.preventDefault();
    event.stopPropagation();
    this.onDataCallback(output);
    if (data) {
      this.recordBeforeInputData(data);
    }
  }

  /**
   * Handle compositionstart event
   */
  private handleCompositionStart(_event: CompositionEvent): void {
    if (this.isDisposed) return;
    this.isComposing = true;
  }

  /**
   * Handle compositionupdate event
   */
  private handleCompositionUpdate(_event: CompositionEvent): void {
    if (this.isDisposed) return;
    // We could track the current composition string here if we wanted to
    // display it in a custom way, but for now we rely on the browser's
    // input method editor UI.
  }

  /**
   * Handle compositionend event
   */
  private handleCompositionEnd(event: CompositionEvent): void {
    if (this.isDisposed) return;
    this.isComposing = false;

    const data = event.data;
    if (data && data.length > 0) {
      if (this.shouldIgnoreCompositionEnd(data)) {
        this.cleanupCompositionTextNodes();
        return;
      }
      this.onDataCallback(data);
      this.recordCompositionData(data);
    }

    this.cleanupCompositionTextNodes();
  }

  /**
   * Cleanup text nodes in container after composition
   */
  private cleanupCompositionTextNodes(): void {
    // Cleanup text nodes in container (fix for duplicate text display)
    // When the container is contenteditable, the browser might insert text nodes
    // upon composition end. We need to remove them to prevent duplicate display.
    if (this.container && this.container.childNodes) {
      for (let i = this.container.childNodes.length - 1; i >= 0; i--) {
        const node = this.container.childNodes[i];
        // Node.TEXT_NODE === 3
        if (node.nodeType === 3) {
          this.container.removeChild(node);
        }
      }
    }
  }

  // ==========================================================================
  // Mouse Event Handling (for terminal mouse tracking)
  // ==========================================================================

  /**
   * Convert pixel coordinates to terminal cell coordinates
   */
  private pixelToCell(event: MouseEvent): { col: number; row: number } | null {
    if (!this.mouseConfig) return null;

    const dims = this.mouseConfig.getCellDimensions();
    const offset = this.mouseConfig.getCanvasOffset();

    if (dims.width <= 0 || dims.height <= 0) return null;

    const x = event.clientX - offset.left;
    const y = event.clientY - offset.top;

    // Convert to 1-based cell coordinates (terminal uses 1-based)
    const col = Math.floor(x / dims.width) + 1;
    const row = Math.floor(y / dims.height) + 1;

    // Clamp to the grid: a drag that leaves the terminal reports its edge cell
    const grid = this.mouseConfig.getGridSize();
    return {
      col: Math.min(Math.max(1, col), Math.max(1, grid.cols)),
      row: Math.min(Math.max(1, row), Math.max(1, grid.rows)),
    };
  }

  /**
   * Get modifier flags for mouse event
   */
  private getMouseModifiers(event: MouseEvent): number {
    let mods = 0;
    if (event.shiftKey) mods |= 4;
    if (event.metaKey) mods |= 8; // Meta (Cmd on Mac)
    if (event.ctrlKey) mods |= 16;
    return mods;
  }

  /**
   * Encode mouse event as SGR sequence
   * SGR format: \x1b[<Btn;Col;RowM (press/motion) or \x1b[<Btn;Col;Rowm (release)
   */
  private encodeMouseSGR(
    button: number,
    col: number,
    row: number,
    isRelease: boolean,
    modifiers: number
  ): string {
    const btn = button + modifiers;
    const suffix = isRelease ? 'm' : 'M';
    return `\x1b[<${btn};${col};${row}${suffix}`;
  }

  /**
   * Encode mouse event as X10/normal sequence (legacy format)
   * Format: \x1b[M<Btn+32><Col+32><Row+32>
   */
  private encodeMouseX10(button: number, col: number, row: number, modifiers: number): string {
    // X10 format adds 32 to all values and encodes as characters
    // Button encoding: 0=left, 1=middle, 2=right, 3=release
    const btn = button + modifiers + 32;
    const colChar = String.fromCharCode(Math.min(col + 32, 255));
    const rowChar = String.fromCharCode(Math.min(row + 32, 255));
    return `\x1b[M${String.fromCharCode(btn)}${colChar}${rowChar}`;
  }

  /**
   * Send mouse event to terminal
   */
  private sendMouseEvent(
    button: number,
    col: number,
    row: number,
    isRelease: boolean,
    event: MouseEvent
  ): void {
    const modifiers = this.getMouseModifiers(event);
    this.lastMouseCell = { col, row };

    // Check if SGR extended mode is enabled (mode 1006)
    const useSGR = this.mouseConfig?.hasSgrMouseMode?.() ?? true;

    let sequence: string;
    if (useSGR) {
      sequence = this.encodeMouseSGR(button, col, row, isRelease, modifiers);
    } else {
      // X10/normal mode doesn't support release events directly
      // Button 3 means release in X10 mode
      const x10Button = isRelease ? 3 : button;
      sequence = this.encodeMouseX10(x10Button, col, row, modifiers);
    }

    this.onDataCallback(sequence);
  }

  /** Terminal button number for a DOM button: 0 left, 1 middle, 2 right. */
  private static readonly DOM_BUTTON_BITS: Record<number, number> = { 0: 1, 1: 4, 2: 2 }; // terminal bit -> DOM `buttons` bit

  /**
   * Handle mousedown event
   */
  private handleMouseDown(event: MouseEvent): void {
    if (this.isDisposed) return;
    if (!this.mouseConfig?.hasMouseTracking()) return;
    if (event.shiftKey) return; // Shift selects in the terminal instead
    if (event.button > 2) return;

    const cell = this.pixelToCell(event);
    if (!cell) return;

    const button = event.button;
    this.mouseButtonsPressed |= 1 << button;
    this.listenForDrag(true);
    this.sendMouseEvent(button, cell.col, cell.row, false, event);
  }

  /**
   * Handle mouseup anywhere in the document while a reported button is held
   */
  private handleMouseUp(event: MouseEvent): void {
    if (this.isDisposed) return;
    const button = event.button;
    if (button > 2 || !(this.mouseButtonsPressed & (1 << button))) return;
    this.mouseButtonsPressed &= ~(1 << button);
    if (this.mouseButtonsPressed === 0) this.listenForDrag(false);
    if (!this.mouseConfig?.hasMouseTracking()) return;
    const cell = this.pixelToCell(event);
    if (cell) this.sendMouseEvent(button, cell.col, cell.row, true, event);
  }

  /**
   * Handle mousemove: over the terminal (`dragging` false) or, while a button is held, anywhere
   */
  private handleMouseMove(event: MouseEvent, dragging: boolean): void {
    if (this.isDisposed) return;
    // During a drag the document listener reports; the container listener would repeat it.
    if (!dragging && this.dragListening) return;
    if (!this.mouseConfig?.hasMouseTracking()) {
      this.releaseAllButtons(null);
      return;
    }

    // A button the browser no longer reports as down was released where we couldn't see it.
    for (const [bit, domBit] of Object.entries(InputHandler.DOM_BUTTON_BITS)) {
      const button = Number(bit);
      if (this.mouseButtonsPressed & (1 << button) && !(event.buttons & domBit)) {
        this.mouseButtonsPressed &= ~(1 << button);
        const cell = this.pixelToCell(event);
        if (cell) this.sendMouseEvent(button, cell.col, cell.row, true, event);
      }
    }
    if (this.mouseButtonsPressed === 0) this.listenForDrag(false);
    if (event.shiftKey) return;

    // Mode 1002 = button motion, Mode 1003 = any motion
    const hasButtonMotion = this.getModeCallback?.(1002) ?? false;
    const hasAnyMotion = this.getModeCallback?.(1003) ?? false;
    if (!hasButtonMotion && !hasAnyMotion) return;
    if (!hasAnyMotion && this.mouseButtonsPressed === 0) return;

    const cell = this.pixelToCell(event);
    if (!cell) return;

    // Motion flag 32 plus the held button, or 3 (no button) for any-motion reports
    let button = 32 + 3;
    if (this.mouseButtonsPressed & 1) button = 32;
    else if (this.mouseButtonsPressed & 2) button = 33;
    else if (this.mouseButtonsPressed & 4) button = 34;

    this.sendMouseEvent(button, cell.col, cell.row, false, event);
  }

  /** Follow the pointer on the whole document while a reported button is held. */
  private listenForDrag(on: boolean): void {
    if (on === this.dragListening || typeof document === 'undefined') return;
    this.dragListening = on;
    if (on) {
      document.addEventListener('mousemove', this.dragMoveListener, true);
      document.addEventListener('mouseup', this.dragUpListener, true);
      window.addEventListener('blur', this.blurListener);
    } else {
      document.removeEventListener('mousemove', this.dragMoveListener, true);
      document.removeEventListener('mouseup', this.dragUpListener, true);
      window.removeEventListener('blur', this.blurListener);
    }
  }

  /**
   * Release every held button, e.g. when the window loses focus mid-drag: the program
   * would otherwise keep dragging until it saw a release. `event` gives the position.
   */
  releaseAllButtons(event: MouseEvent | null): void {
    const held = this.mouseButtonsPressed;
    this.mouseButtonsPressed = 0;
    this.listenForDrag(false);
    if (!held || this.isDisposed || !this.mouseConfig?.hasMouseTracking()) return;
    const cell = event ? this.pixelToCell(event) : this.lastMouseCell;
    if (!cell) return;
    for (let button = 0; button < 3; button++) {
      if (held & (1 << button)) {
        this.sendMouseEvent(button, cell.col, cell.row, true, event ?? new MouseEvent('mouseup'));
      }
    }
  }

  /**
   * Handle wheel event (scroll)
   */
  handleWheel(event: WheelEvent): void {
    if (this.isDisposed) return;
    if (!this.mouseConfig?.hasMouseTracking()) return;

    // Prevent default scrolling when mouse tracking is active
    event.preventDefault();

    const cell = this.pixelToCell(event);
    if (!cell) return;

    // Trackpads send many small pixel deltas: add them up and report once a whole line has
    // passed, at most one report per event, as xterm.js does. tmux scrolls several lines per report.
    let lines: number;
    if (event.deltaMode === WheelEvent.DOM_DELTA_LINE) {
      lines = event.deltaY;
    } else if (event.deltaMode === WheelEvent.DOM_DELTA_PAGE) {
      lines = event.deltaY * (this.mouseConfig.getGridSize().rows || 1);
    } else {
      const height = this.mouseConfig.getCellDimensions().height || 16;
      lines = event.deltaY / height;
    }
    if (lines === 0) return;
    if (Math.sign(lines) !== Math.sign(this.wheelRemainder)) this.wheelRemainder = 0;
    this.wheelRemainder += lines;
    if (Math.abs(this.wheelRemainder) < 1) return;
    const down = this.wheelRemainder > 0;
    this.wheelRemainder -= Math.trunc(this.wheelRemainder);

    // Wheel events: button 64 = scroll up, button 65 = scroll down
    this.sendMouseEvent(down ? 65 : 64, cell.col, cell.row, false, event);
  }

  /**
   * Emit paste data with bracketed paste support
   */
  private emitPasteData(text: string): void {
    const hasBracketedPaste = this.getModeCallback?.(2004) ?? false;

    if (hasBracketedPaste) {
      this.onDataCallback('\x1b[200~' + text + '\x1b[201~');
    } else {
      this.onDataCallback(text);
    }
  }

  /**
   * Record keydown data for beforeinput de-duplication
   */
  private recordKeyDownData(data: string): void {
    this.lastKeyDownData = data;
    this.lastKeyDownTime = this.getNow();
  }

  /**
   * Record paste data for beforeinput de-duplication
   */
  private recordPasteData(data: string, source: 'paste' | 'beforeinput'): void {
    this.lastPasteData = data;
    this.lastPasteTime = this.getNow();
    this.lastPasteSource = source;
  }

  /**
   * Check if beforeinput should be ignored due to a recent keydown
   */
  private shouldIgnoreBeforeInput(data: string): boolean {
    if (!this.lastKeyDownData) {
      return false;
    }
    const now = this.getNow();
    const isDuplicate =
      now - this.lastKeyDownTime < InputHandler.BEFORE_INPUT_IGNORE_MS &&
      this.lastKeyDownData === data;
    this.lastKeyDownData = null;
    return isDuplicate;
  }

  /**
   * Check if beforeinput text should be ignored due to a recent composition end
   */
  private shouldIgnoreBeforeInputFromComposition(data: string): boolean {
    if (!this.lastCompositionData) {
      return false;
    }
    const now = this.getNow();
    const isDuplicate =
      now - this.lastCompositionTime < InputHandler.BEFORE_INPUT_IGNORE_MS &&
      this.lastCompositionData === data;
    if (isDuplicate) {
      this.lastCompositionData = null;
    }
    return isDuplicate;
  }

  /**
   * Check if composition end should be ignored due to a recent beforeinput text
   */
  private shouldIgnoreCompositionEnd(data: string): boolean {
    if (!this.lastBeforeInputData) {
      return false;
    }
    const now = this.getNow();
    const isDuplicate =
      now - this.lastBeforeInputTime < InputHandler.BEFORE_INPUT_IGNORE_MS &&
      this.lastBeforeInputData === data;
    if (isDuplicate) {
      this.lastBeforeInputData = null;
    }
    return isDuplicate;
  }

  /**
   * Record beforeinput text for composition de-duplication
   */
  private recordBeforeInputData(data: string): void {
    this.lastBeforeInputData = data;
    this.lastBeforeInputTime = this.getNow();
  }

  /**
   * Record composition end data for beforeinput de-duplication
   */
  private recordCompositionData(data: string): void {
    this.lastCompositionData = data;
    this.lastCompositionTime = this.getNow();
  }

  /**
   * Check if paste should be ignored due to a recent paste event from another source
   */
  private shouldIgnorePasteEvent(data: string, source: 'paste' | 'beforeinput'): boolean {
    if (!this.lastPasteData) {
      return false;
    }
    if (this.lastPasteSource === source) {
      return false;
    }
    const now = this.getNow();
    const isDuplicate =
      now - this.lastPasteTime < InputHandler.BEFORE_INPUT_IGNORE_MS && this.lastPasteData === data;
    if (isDuplicate) {
      this.lastPasteData = null;
      this.lastPasteSource = null;
    }
    return isDuplicate;
  }

  /**
   * Get current time in milliseconds
   */
  private getNow(): number {
    return typeof performance !== 'undefined' && typeof performance.now === 'function'
      ? performance.now()
      : Date.now();
  }

  /**
   * Dispose the InputHandler and remove event listeners
   */
  dispose(): void {
    if (this.isDisposed) return;

    if (this.keydownListener) {
      this.container.removeEventListener('keydown', this.keydownListener);
      this.keydownListener = null;
    }

    if (this.keypressListener) {
      this.container.removeEventListener('keypress', this.keypressListener);
      this.keypressListener = null;
    }

    if (this.pasteListener) {
      this.container.removeEventListener('paste', this.pasteListener);
      if (this.inputElement && this.inputElement !== this.container) {
        this.inputElement.removeEventListener('paste', this.pasteListener);
      }
      this.pasteListener = null;
    }

    if (this.beforeInputListener && this.inputElement) {
      this.inputElement.removeEventListener('beforeinput', this.beforeInputListener);
      this.beforeInputListener = null;
    }

    if (this.containerBeforeInputListener) {
      this.container.removeEventListener('beforeinput', this.containerBeforeInputListener);
      this.containerBeforeInputListener = null;
    }

    if (this.compositionStartListener) {
      this.container.removeEventListener('compositionstart', this.compositionStartListener);
      this.compositionStartListener = null;
    }

    if (this.compositionUpdateListener) {
      this.container.removeEventListener('compositionupdate', this.compositionUpdateListener);
      this.compositionUpdateListener = null;
    }

    if (this.compositionEndListener) {
      this.container.removeEventListener('compositionend', this.compositionEndListener);
      this.compositionEndListener = null;
    }

    if (this.mousedownListener) {
      this.container.removeEventListener('mousedown', this.mousedownListener);
      this.mousedownListener = null;
    }

    this.listenForDrag(false);

    if (this.mousemoveListener) {
      this.container.removeEventListener('mousemove', this.mousemoveListener);
      this.mousemoveListener = null;
    }

    this.isDisposed = true;
  }

  /**
   * Check if handler is disposed
   */
  isActive(): boolean {
    return !this.isDisposed;
  }
}

const BASE_PUNCTUATION: Record<string, string | undefined> = {
  Space: ' ',
  Minus: '-',
  Equal: '=',
  BracketLeft: '[',
  BracketRight: ']',
  Backslash: '\\',
  Semicolon: ';',
  Quote: "'",
  Backquote: '`',
  Comma: ',',
  Period: '.',
  Slash: '/',
};

/**
 * The unmodified US-layout character for a physical key. Use it when Alt as
 * Meta needs a base character but the browser reports an Option-generated glyph.
 */
function baseCharacter(code: string): string | undefined {
  const letter = /^Key([A-Z])$/.exec(code);
  if (letter) return letter[1].toLowerCase();
  const digit = /^Digit([0-9])$/.exec(code);
  return digit ? digit[1] : BASE_PUNCTUATION[code];
}
