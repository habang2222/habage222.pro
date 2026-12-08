(() => {
  'use strict';
  const byId = id => document.getElementById(id);
  const list = byId('blog-list'), feed = byId('blog-feed'), detail = byId('blog-post');
  const editor = byId('blog-editor'), form = byId('blog-form'), keep = byId('blog-keep');
  const status = byId('blog-status'), more = byId('blog-more'), write = byId('blog-write');
  const cancel = byId('blog-cancel'), progress = byId('blog-progress');
  const progressBar = progress.querySelector('progress'), progressLabel = byId('blog-progress-label');
  const attachments = byId('blog-attach'), picker = byId('blog-file-picker');
  const dropZone = byId('blog-drop-zone'), queued = byId('blog-file-queue'), fileSummary = byId('blog-file-summary');
  const date = new Intl.DateTimeFormat('ko-KR', {dateStyle:'medium', timeStyle:'short'});
  const queuedFiles = [];
  let session = window.habangSession, activePost = null, editPost = null, next = null;
  let requestVersion = 0, transfer = null;

  function node(tag, text, className) {
    const item = document.createElement(tag);
    if (text !== undefined) item.textContent = text;
    if (className) item.className = className;
    return item;
  }
  function button(text, handler, className = 'action') {
    const item = node('button', text, className);
    item.type = 'button';
    item.addEventListener('click', handler);
    return item;
  }
  function message(text, error = false) {
    status.hidden = !text;
    status.textContent = text;
    status.classList.toggle('error', error);
  }
  function signIn() {
    window.dispatchEvent(new Event(session?.user ? 'habang:register' : 'habang:login'));
  }
  async function api(path, {method = 'GET', data, chunk, signal, token = session?.csrfToken} = {}) {
    const headers = method === 'GET' ? {} : {
      'Content-Type': chunk ? 'application/octet-stream' : 'application/json',
      'X-CSRF-Token': token || ''
    };
    const response = await fetch('/api/blog' + path, {
      method, headers, body: chunk ?? (data === undefined ? undefined : JSON.stringify(data)),
      cache:'no-store', signal
    });
    if (response.status === 204) return null;
    const result = await response.json().catch(() => ({}));
    if (response.ok) return result;
    const error = new Error(result.error || '서버에 연결하지 못했습니다. 잠시 후 다시 시도해 주세요.');
    error.status = response.status;
    error.received = result.received;
    throw error;
  }
  function postUrl(id) { return id ? '?post=' + id : location.pathname; }
  function metadata(post) {
    return node('p', `${post.author} · ${date.format(post.created * 1000)}${post.updated !== post.created ? ' · 수정됨' : ''}`, 'blog-meta');
  }
  function fileSize(bytes) {
    const units = ['B','KB','MB','GB','TB','PB'];
    let i = 0;
    while (bytes >= 1024 && i < units.length - 1) { bytes /= 1024; i++; }
    return `${new Intl.NumberFormat('ko-KR', {maximumFractionDigits:1}).format(bytes)} ${units[i]}`;
  }
  function renderFiles() {
    queued.replaceChildren();
    queued.hidden = queuedFiles.length === 0;
    const bytes = queuedFiles.reduce((sum, file) => sum + file.size, 0);
    fileSummary.textContent = queued.hidden ? '' : `첨부할 파일 ${queuedFiles.length}개 · ${fileSize(bytes)}`;
    queuedFiles.forEach((file, index) => {
      const item = node('li');
      const name = node('span', file.name);
      name.append(node('span', ' · ' + fileSize(file.size), 'muted'));
      const remove = button('제거', () => {
        queuedFiles.splice(index, 1);
        renderFiles();
        const buttons = queued.querySelectorAll('button');
        (buttons[Math.min(index, buttons.length - 1)] || picker).focus();
      }, 'text-button');
      remove.setAttribute('aria-label', file.name + ' 제거');
      item.append(name, remove);
      queued.append(item);
    });
  }
  function addFiles(files) {
    if (transfer || !files.length) return;
    for (const file of files) queuedFiles.push(file);
    renderFiles();
  }
  picker.addEventListener('change', () => {
    addFiles(picker.files);
    picker.value = '';
  });
  dropZone.addEventListener('dragover', event => {
    if (!event.dataTransfer.types.includes('Files')) return;
    event.preventDefault();
    event.dataTransfer.dropEffect = transfer ? 'none' : 'copy';
    dropZone.classList.toggle('is-dragover', !transfer);
  });
  dropZone.addEventListener('dragleave', () => dropZone.classList.remove('is-dragover'));
  dropZone.addEventListener('drop', event => {
    event.preventDefault();
    dropZone.classList.remove('is-dragover');
    addFiles(event.dataTransfer.files);
  });
  function renderPost() {
    const post = activePost;
    if (!post) return;
    detail.replaceChildren();
    const back = node('a', '← 글 목록', 'back-link');
    back.href = postUrl(null);
    detail.append(back, node('h2', post.title, 'blog-post-title'), metadata(post));
    if (post.body) detail.append(node('p', post.body, 'blog-body'));
    if (post.files.length) {
      const items = node('ul', undefined, 'blog-attachments');
      for (const file of post.files) {
        const li = node('li');
        const link = node('a', file.name);
        link.href = '/api/blog/files/' + file.id;
        link.addEventListener('click', event => {
          if (!session?.user?.verified || !session.user.registrationComplete) {
            event.preventDefault();
            signIn();
          }
        });
        li.append(link, node('span', ' · ' + fileSize(file.size), 'muted'));
        items.append(li);
      }
      detail.append(node('h3', '첨부 파일'), items);
    }
    if (post.mayEdit && session?.user) {
      const actions = node('div', undefined, 'button-row');
      actions.append(button('수정', () => openEditor(post)), button('삭제', async event => {
        if (!window.confirm('이 글과 첨부 파일을 삭제할까요?')) return;
        event.currentTarget.disabled = true;
        try {
          await api('/posts/' + post.id, {method:'DELETE', data:{}});
          history.replaceState(null, '', postUrl(null));
          closeEditor();
          await refresh();
          message('글과 첨부 파일을 삭제했습니다.');
        } catch (error) {
          message(error.message, true);
          renderPost();
        }
      }, 'action danger'));
      detail.append(actions);
    }
  }
  async function loadFeed(before, version) {
    const result = await api('/posts' + (before ? '?before=' + before : ''));
    if (version !== requestVersion) return;
    if (!before) list.replaceChildren();
    for (const post of result.posts) {
      const card = node('article', undefined, 'panel');
      const title = node('h2'), link = node('a', post.title);
      link.href = postUrl(post.id);
      title.append(link);
      card.append(title, metadata(post));
      if (post.excerpt) card.append(node('p', post.excerpt, 'blog-excerpt'));
      if (post.files) card.append(node('p', '첨부 파일 ' + post.files + '개', 'muted'));
      list.append(card);
    }
    if (!before && !result.posts.length) list.append(node('p', '아직 등록된 글이 없습니다.', 'notice'));
    next = result.next;
    more.hidden = !next;
  }
  async function refresh() {
    const version = ++requestVersion;
    const id = new URLSearchParams(location.search).get('post');
    write.hidden = false;
    write.textContent = session?.user ? '글 쓰기' : '로그인하고 글 쓰기';
    try {
      if (/^[1-9][0-9]*$/.test(id || '')) {
        const post = await api('/posts/' + id);
        if (version !== requestVersion) return;
        activePost = post;
        renderPost();
        detail.hidden = false;
        feed.hidden = true;
      } else {
        activePost = null;
        detail.hidden = true;
        feed.hidden = false;
        await loadFeed(null, version);
      }
    } catch (error) {
      if (version !== requestVersion) return;
      if (id && error.status === 404) {
        history.replaceState(null, '', postUrl(null));
        await refresh();
        message('삭제됐거나 찾을 수 없는 글입니다.', true);
      } else message(error.message, true);
    }
  }
  more.addEventListener('click', async () => {
    more.disabled = true;
    try { await loadFeed(next, requestVersion); }
    catch (error) { message(error.message, true); }
    finally { more.disabled = false; }
  });
  function openEditor(post = null) {
    if (!session?.user) { signIn(); return; }
    if (transfer || !editor.hidden) return;
    editPost = post;
    byId('blog-editor-title').textContent = post ? '글 수정' : '새 글';
    form.elements.title.value = post?.title || '';
    form.elements.body.value = post?.body || '';
    keep.hidden = !post?.files.length;
    const checks = keep.querySelector('div');
    checks.replaceChildren();
    for (const file of post?.files || []) {
      const label = node('label');
      const input = node('input');
      input.type = 'checkbox';
      input.name = 'keepFiles';
      input.value = file.id;
      input.checked = true;
      label.append(input, document.createTextNode(file.name));
      checks.append(label);
    }
    message('');
    editor.hidden = false;
    form.elements.title.focus();
  }
  function closeEditor() {
    form.reset();
    queuedFiles.length = 0;
    renderFiles();
    editor.hidden = true;
    progress.hidden = true;
    editPost = null;
  }
  write.addEventListener('click', () => openEditor());
  cancel.addEventListener('click', () => {
    if (transfer) {
      if (!transfer.publishing) transfer.controller.abort();
    } else closeEditor();
  });
  async function sendChunk(id, start, end, chunk, options) {
    for (let attempt = 0; ; attempt++) {
      try {
        return await api(`/uploads/${id}?offset=${start}`, {...options, method:'PUT', chunk});
      } catch (error) {
        if (error.status === 409 && error.received === end) return;
        if (options.signal.aborted || attempt === 2 ||
            (error.status && ![502,503,504,524].includes(error.status))) throw error;
      }
    }
  }
  form.addEventListener('submit', async event => {
    event.preventDefault();
    if (transfer || !session?.user) return;
    const values = new FormData(form);
    const files = queuedFiles.slice();
    if (!values.get('title').trim() || (!values.get('body').trim() && !files.length && !values.getAll('keepFiles').length)) {
      message('제목을 쓰고 본문이나 파일을 추가해 주세요.', true);
      return;
    }
    const total = files.reduce((sum, file) => sum + file.size, 0);
    let sent = 0;
    const uploads = [];
    const controller = new AbortController();
    const options = {signal:controller.signal, token:session.csrfToken};
    transfer = {controller, publishing:false, resetEditor:false};
    form.querySelectorAll('input,textarea,button[type=submit]').forEach(input => { input.disabled = true; });
    attachments.disabled = true;
    cancel.textContent = '업로드 취소';
    message('');
    try {
      progress.hidden = !files.length;
      progressBar.value = 0;
      const showProgress = (file, index) => {
        progressLabel.textContent = `${index + 1}/${files.length} · ${file.name} · ${fileSize(sent)} / ${fileSize(total)}`;
        progressBar.value = total ? Math.floor(sent / total * 100) : 0;
      };
      for (const [index, file] of files.entries()) {
        showProgress(file, index);
        const {id, chunkSize} = await api('/uploads', {...options, method:'POST',
          data:{name:file.name, size:file.size}});
        uploads.push(id);
        for (let offset = 0; offset < file.size; offset += chunkSize) {
          const end = Math.min(offset + chunkSize, file.size);
          await sendChunk(id, offset, end, file.slice(offset,end), options);
          sent += end - offset;
          showProgress(file, index);
        }
      }
      transfer.publishing = true;
      cancel.disabled = true;
      progressBar.value = 100;
      progressLabel.textContent = '글을 저장하고 있습니다…';
      const saved = await api(editPost ? '/posts/' + editPost.id : '/posts', {
        ...options, method:editPost ? 'PATCH' : 'POST',
        data:{title:values.get('title'), body:values.get('body'), uploads,
          keepFiles:values.getAll('keepFiles'), revision:editPost?.revision}
      });
      closeEditor();
      history.pushState(null, '', postUrl(saved.id));
      await refresh();
      message('글을 저장했습니다.');
    } catch (error) {
      message(controller.signal.aborted ? '업로드를 취소했습니다.' : error.message, true);
      await Promise.allSettled(uploads.map(id => api('/uploads/' + id, {method:'DELETE', data:{}, token:options.token})));
    } finally {
      if (transfer.resetEditor) closeEditor();
      transfer = null;
      progress.hidden = true;
      cancel.textContent = '취소';
      cancel.disabled = false;
      form.querySelectorAll('input,textarea,button[type=submit]').forEach(input => { input.disabled = false; });
      attachments.disabled = false;
    }
  });
  window.addEventListener('habang:session', event => {
    if (session?.user?.id !== event.detail?.user?.id) {
      if (transfer) {
        transfer.resetEditor = true;
        if (!transfer.publishing) transfer.controller.abort();
      } else closeEditor();
    }
    session = event.detail;
    refresh();
  });
  window.addEventListener('popstate', () => { if (!transfer) closeEditor(); refresh(); });
  refresh();
})();
