// בלי לפתוח (/more/shortcut): the two personal links, copy buttons, and replacing the links with an undo.
(function () {
    var dataEl = document.getElementById('shortcut-data');
    var root = document.getElementById('shortcut-root');
    if (!dataEl || !root) return;
    var PAGE_DATA = JSON.parse(dataEl.textContent);
    var state = { token: PAGE_DATA.token, version: PAGE_DATA.version };

    function toast(msg, actionLabel, onAction) {
        if (typeof window.AppToast === 'function') window.AppToast(msg, actionLabel, onAction, actionLabel ? 6000 : 0);
    }

    function linkFor(kind) {
        return location.origin + '/api/shortcut/' + state.token + '/' + kind;
    }

    function render() {
        root.querySelectorAll('[data-shortcut-link]').forEach(function (input) {
            input.value = linkFor(input.getAttribute('data-shortcut-link'));
        });
    }

    function copyText(text, input) {
        if (navigator.clipboard && window.isSecureContext) {
            return navigator.clipboard.writeText(text);
        }
        return new Promise(function (resolve, reject) {
            input.focus();
            input.select();
            input.setSelectionRange(0, text.length);
            try {
                if (document.execCommand('copy')) resolve(); else reject(new Error('copy'));
            } catch (err) {
                reject(err);
            }
        });
    }

    root.addEventListener('click', function (e) {
        var btn = e.target.closest('[data-shortcut-copy]');
        if (!btn) return;
        var kind = btn.getAttribute('data-shortcut-copy');
        var input = root.querySelector('[data-shortcut-link="' + kind + '"]');
        if (!input) return;
        copyText(linkFor(kind), input).then(function () {
            toast('הועתק');
        }).catch(function () {
            input.focus();
            input.select();
        });
    });

    function post(body) {
        return fetch('/api/shortcut/rotate', {
            method: 'POST',
            credentials: 'same-origin',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(body),
        }).then(function (r) {
            if (!r.ok) throw new Error(String(r.status));
            return r.json();
        }).then(function (data) {
            state.token = data.token;
            state.version = data.version;
            render();
            return data;
        });
    }

    var rotateBtn = root.querySelector('[data-shortcut-rotate]');
    if (rotateBtn) {
        rotateBtn.addEventListener('click', function () {
            var previous = state.version;
            rotateBtn.disabled = true;
            post({}).then(function () {
                toast('הקישורים הוחלפו. הקיצור הישן הפסיק לעבוד', 'בטל', function () {
                    post({ restore: previous }).catch(function () {
                        toast('לא הצלחנו להחזיר את הקישורים');
                    });
                });
            }).catch(function () {
                toast('לא הצלחנו להחליף את הקישורים');
            }).then(function () {
                rotateBtn.disabled = false;
            });
        });
    }

    render();
})();
