(() => {
  const $ = id => document.getElementById(id);
  let state;
  const controls = new Map();
  let checkedRelease = null;
  let recording = null;
  let suppressMouseAction = false;

  const KEY_NAMES = {
    Enter: 'enter', Escape: 'esc', Backspace: 'backspace', Tab: 'tab', Space: 'space',
    ScrollLock: 'scrolllock', Pause: 'pause', CapsLock: 'capslock', PrintScreen: 'printscreen',
    Insert: 'insert', Delete: 'delete', Home: 'home', End: 'end', PageUp: 'pageup', PageDown: 'pagedown',
    ArrowUp: 'up', ArrowDown: 'down', ArrowLeft: 'left', ArrowRight: 'right', ContextMenu: 'contextmenu',
    NumLock: 'numlock', NumpadAdd: 'numadd', NumpadSubtract: 'numsubtract',
    NumpadMultiply: 'nummultiply', NumpadDivide: 'numdivide', NumpadDecimal: 'numdecimal', NumpadEnter: 'numenter',
    Minus: '-', Equal: '=', BracketLeft: '[', BracketRight: ']', Backslash: '\\', IntlBackslash: '\\',
    Semicolon: ';', Quote: "'", Backquote: '`', Comma: ',', Period: '.', Slash: '/',
  };
  const MODIFIERS = {
    ControlLeft: 'ctrl', ControlRight: 'ctrl', ShiftLeft: 'shift', ShiftRight: 'shift',
    AltLeft: 'alt', AltRight: 'alt', MetaLeft: 'win', MetaRight: 'win',
  };
  const KEY_LABELS = {
    ctrl: 'Ctrl', shift: 'Shift', alt: 'Alt', win: 'Win', esc: 'Esc', scrolllock: 'Scroll Lock',
    capslock: 'Caps Lock', printscreen: 'Print Screen', pageup: 'Page Up', pagedown: 'Page Down',
    numlock: 'Num Lock', numadd: 'Numpad +', numsubtract: 'Numpad -', nummultiply: 'Numpad *',
    numdivide: 'Numpad /', numdecimal: 'Numpad .', numenter: 'Numpad Enter', contextmenu: 'Menu',
    mouse1: 'Left mouse', mouse2: 'Right mouse', mouse3: 'Middle mouse', mouse4: 'Mouse back', mouse5: 'Mouse forward',
  };

  function keyName(event) {
    if (/^Key[A-Z]$/.test(event.code)) return event.code.slice(3).toLowerCase();
    if (/^Digit[0-9]$/.test(event.code)) return event.code.slice(5);
    if (/^Numpad[0-9]$/.test(event.code)) return `num${event.code.slice(6)}`;
    if (/^F([1-9]|1[0-9]|2[0-4])$/.test(event.code)) return event.code.toLowerCase();
    return KEY_NAMES[event.code] || null;
  }

  function hotkeyLabel(value) {
    if (!value) return 'Click to record';
    return value.split('+').map(part => {
      if (KEY_LABELS[part]) return KEY_LABELS[part];
      if (/^(num|f)\d+$/.test(part)) return part.replace(/^num/, 'Numpad ').toUpperCase();
      if (/^(up|down|left|right|insert|delete|home|end|enter|tab|space|backspace|pause)$/.test(part)) {
        return part[0].toUpperCase() + part.slice(1);
      }
      return part;
    }).join(' + ');
  }

  function showHotkey(input) {
    input.textContent = hotkeyLabel(input.dataset.value);
    input.classList.toggle('empty', !input.dataset.value);
  }

  function stopRecording() {
    if (!recording) return;
    recording.classList.remove('recording');
    showHotkey(recording);
    recording = null;
  }

  function recordHotkey(input, value) {
    input.dataset.value = value;
    input.removeAttribute('aria-invalid');
    stopRecording();
  }

  function recordingModifiers(event) {
    return [
      event.ctrlKey ? 'ctrl' : '', event.altKey ? 'alt' : '',
      event.shiftKey ? 'shift' : '', event.metaKey ? 'win' : '',
    ].filter(Boolean);
  }

  function node(tag, className, text) {
    const element = document.createElement(tag);
    if (className) element.className = className;
    if (text !== undefined) element.textContent = text;
    return element;
  }

  async function api(path, body) {
    const response = await fetch(path, {
      method: body === undefined ? 'GET' : 'POST',
      headers: body === undefined ? {} : { 'Content-Type': 'application/json' },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error || `HTTP ${response.status}`);
    return data;
  }

  function notice(text, kind = '') {
    $('notice').textContent = text;
    $('notice').className = `alert ${kind}`.trim();
  }

  function showPage(name) {
    stopRecording();
    document.querySelectorAll('.set-tab').forEach(button => {
      const active = button.dataset.page === name;
      button.classList.toggle('active', active);
      if (active) button.setAttribute('aria-current', 'page');
      else button.removeAttribute('aria-current');
    });
    document.querySelectorAll('.set-pane').forEach(pane => { pane.hidden = pane.dataset.pane !== name; });
    const heading = document.querySelector(`[data-pane="${name}"] h1`);
    document.title = `${heading.textContent} | Neha Captcha`;
    heading.focus({ preventScroll: true });
  }

  function buildField(field) {
    const row = node('div', 'set-row');
    const label = node('label', '', field.label);
    label.htmlFor = `field-${field.key}`;
    label.className = 'field-label';
    const hint = node('span', 'set-sub', field.hint || '');
    hint.id = `hint-${field.key}`;
    const labels = node('div');
    labels.append(label, hint);
    const control = node('div', 'control');
    let input;
    if (field.kind === 'bool') {
      input = node('input', 'toggle');
      input.type = 'checkbox';
      input.setAttribute('role', 'switch');
    } else if (field.kind === 'choice') {
      input = node('select');
      field.choices.forEach(choice => {
        const option = node('option', '', choice);
        option.value = choice;
        input.append(option);
      });
    } else if (field.kind === 'hotkey') {
      input = node('button', 'hotkey-input');
      input.type = 'button';
      input.dataset.value = '';
      input.addEventListener('click', () => {
        stopRecording();
        recording = input;
        input.classList.add('recording');
        input.textContent = 'Press a key or mouse button…';
      });
    } else {
      input = node('input');
      input.type = field.kind === 'secret' ? 'password' : 'text';
      if (field.kind === 'int') input.inputMode = 'numeric';
      input.autocomplete = 'off';
      input.spellcheck = false;
    }
    input.id = `field-${field.key}`;
    input.name = field.key;
    if (field.hint) input.setAttribute('aria-describedby', hint.id);
    control.append(input);
    if (field.kind === 'hotkey') {
      const clear = node('button', 'btn btn-outline hotkey-clear', 'Clear');
      clear.type = 'button';
      clear.setAttribute('aria-label', `Clear ${field.label.toLowerCase()}`);
      clear.addEventListener('click', () => {
        input.dataset.value = '';
        input.removeAttribute('aria-invalid');
        showHotkey(input);
      });
      control.append(clear);
    }
    row.append(labels, control);
    controls.set(field.key, { field, input });
    return row;
  }

  function renderFields() {
    document.querySelectorAll('[data-fields]').forEach(container => {
      container.replaceChildren();
      state.fields.filter(field => field.page === container.dataset.fields).forEach(field => {
        container.append(buildField(field));
      });
    });
  }

  function fillForm(config = state.config) {
    stopRecording();
    for (const { field, input } of controls.values()) {
      const value = config[field.key];
      if (field.kind === 'bool') input.checked = Boolean(value);
      else if (field.kind === 'hotkey') {
        input.dataset.value = value ?? '';
        showHotkey(input);
      } else if (field.kind === 'list') input.value = Array.isArray(value) ? value.join(', ') : '';
      else input.value = value ?? '';
      input.removeAttribute('aria-invalid');
    }
    $('version').textContent = `v${state.version}`;
    $('update-version').textContent = `v${state.version}`;
    $('about-version').textContent = `v${state.version}`;
    $('pair-row').hidden = !state.canPair;
    $('log-view').textContent = state.log;
    $('log-view').scrollTop = $('log-view').scrollHeight;
    $('log-path').textContent = state.logPath;
    $('log-open').disabled = !state.logPath;
    $('releases-link').href = `https://github.com/${state.config.update_repo}/releases`;
  }

  function collect() {
    const raw = {};
    for (const { field, input } of controls.values()) {
      if (field.kind === 'bool') raw[field.key] = input.checked;
      else if (field.kind === 'hotkey') raw[field.key] = input.dataset.value;
      else if (field.kind === 'list') raw[field.key] = input.value.split(',').map(part => part.trim()).filter(Boolean);
      else if (field.kind === 'int') {
        const text = input.value.trim();
        raw[field.key] = /^-?\d+$/.test(text) ? Number(text) : text;
      } else raw[field.key] = input.value.trim();
    }
    return raw;
  }

  function showFieldError(message) {
    const key = message.match(/^([a-z_]+)\s*=/)?.[1];
    if (!key || !controls.has(key)) return;
    const { field, input } = controls.get(key);
    input.setAttribute('aria-invalid', 'true');
    showPage(field.page);
    input.focus();
  }

  window.addEventListener('keydown', event => {
    if (!recording) return;
    event.preventDefault();
    event.stopPropagation();
    if (event.isComposing || event.repeat) return;
    const modifiers = recordingModifiers(event);
    if (event.code === 'Escape' && modifiers.length === 0) {
      stopRecording();
      return;
    }
    if (MODIFIERS[event.code]) {
      recording.textContent = hotkeyLabel([...modifiers, '…'].join('+'));
      return;
    }
    const key = keyName(event);
    if (!key) {
      recording.textContent = 'Unsupported key — try another';
      return;
    }
    recordHotkey(recording, [...modifiers, key].join('+'));
  }, true);

  window.addEventListener('keyup', event => {
    if (!recording || !MODIFIERS[event.code]) return;
    event.preventDefault();
    event.stopPropagation();
    recording.textContent = hotkeyLabel([...recordingModifiers(event), '…'].join('+'));
  }, true);

  window.addEventListener('pointerdown', event => {
    if (!recording) {
      suppressMouseAction = false;
      return;
    }
    event.preventDefault();
    event.stopPropagation();
    suppressMouseAction = true;
    if (event.button < 0 || event.button > 4) {
      recording.textContent = 'Unsupported mouse button — try another';
      return;
    }
    recordHotkey(recording, [...recordingModifiers(event), `mouse${event.button + 1}`].join('+'));
  }, true);

  ['click', 'auxclick', 'contextmenu'].forEach(type => {
    window.addEventListener(type, event => {
      if (!suppressMouseAction) return;
      event.preventDefault();
      event.stopImmediatePropagation();
      suppressMouseAction = false;
    }, true);
  });
  window.addEventListener('blur', stopRecording);
  window.addEventListener('pagehide', stopRecording);

  document.querySelectorAll('.set-tab').forEach(button => {
    button.addEventListener('click', () => showPage(button.dataset.page));
  });

  $('settings-form').addEventListener('submit', async event => {
    event.preventDefault();
    $('save').disabled = true;
    try {
      const result = await api('api/save', collect());
      state.config = result.config;
      checkedRelease = null;
      $('update-action').hidden = true;
      $('update-status').textContent = 'Settings saved. Check again for the newest release.';
      fillForm();
      notice('Saved. The new settings are being applied.', 'success');
    } catch (error) {
      notice(error.message, 'error');
      String(error.message).split('\n').forEach(showFieldError);
    } finally {
      $('save').disabled = false;
    }
  });

  $('cancel').addEventListener('click', () => {
    fillForm();
    notice('Your unsaved changes were discarded.');
  });

  $('pair').addEventListener('click', async () => {
    try {
      await api('api/pair', {});
      notice('The pairing QR window was opened on the desktop.', 'success');
    } catch (error) {
      notice(error.message, 'error');
    }
  });

  $('log-copy').addEventListener('click', async () => {
    try {
      await navigator.clipboard.writeText($('log-view').textContent);
      notice('Log copied to the clipboard.', 'success');
    } catch (error) {
      notice(`Could not copy the log: ${error.message}`, 'error');
    }
  });

  $('log-open').addEventListener('click', async () => {
    try {
      await api('api/log/open', {});
    } catch (error) {
      notice(error.message, 'error');
    }
  });

  $('update-check').addEventListener('click', async () => {
    $('update-check').disabled = true;
    $('update-action').hidden = true;
    $('update-status').textContent = 'Checking GitHub for the newest release…';
    try {
      const result = await api('api/update/check', {});
      checkedRelease = result.release;
      if (result.status === 'available') {
        $('update-status').textContent = `${result.release.version} is available.`;
        $('update-action').textContent = result.canInstall ? 'Install update' : 'Open release';
        $('update-action').hidden = false;
        $('update-note').textContent = result.canInstall
          ? 'The installer will download, close this app and reopen the new version.'
          : 'This copy opens the release page; nothing is installed automatically.';
      } else {
        $('update-status').textContent = `You are up to date (v${result.current}).`;
        $('update-note').textContent = 'Automatic checks can stay enabled below.';
      }
    } catch (error) {
      $('update-status').textContent = error.message;
    } finally {
      $('update-check').disabled = false;
    }
  });

  $('update-action').addEventListener('click', async () => {
    if (!checkedRelease) return;
    $('update-action').disabled = true;
    try {
      const result = await api('api/update/install', {});
      $('update-status').textContent = result.status === 'installing'
        ? 'The installer is starting; Neha Captcha will close and reopen.'
        : 'The release page was opened.';
      notice(result.status === 'installing' ? 'Installing the update…' : 'Release page opened.', 'success');
    } catch (error) {
      $('update-status').textContent = error.message;
    } finally {
      $('update-action').disabled = false;
    }
  });

  api('api/state').then(result => {
    state = result;
    renderFields();
    fillForm();
    showPage('general');
    document.documentElement.dataset.ready = 'true';
  }).catch(error => notice(error.message, 'error'));
})();
