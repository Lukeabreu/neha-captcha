(() => {
  const $ = id => document.getElementById(id);
  let state;
  const controls = new Map();
  let checkedRelease = null;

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
    for (const { field, input } of controls.values()) {
      const value = config[field.key];
      if (field.kind === 'bool') input.checked = Boolean(value);
      else if (field.kind === 'list') input.value = Array.isArray(value) ? value.join(', ') : '';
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
