// /finances/income: the form's fixed-income mode (labels + what will be booked) and the fixed-income list.
(function () {
    var form = document.getElementById('income-form');
    if (!form) return;
    var box = document.getElementById('income-preview');
    var text = document.getElementById('income-preview-text');
    var skipRow = document.getElementById('income-skip-row');
    var skipText = document.getElementById('income-skip-text');
    var skip = form.elements.skip_existing;
    var request = 0;
    var last = null;

    function showDate(iso) {
        return iso.split('-').reverse().map(Number).join('.');
    }

    function render() {
        if (!last) return;
        var count = last.count - (skip.checked ? last.existing : 0);
        var line = '';
        if (last.count) {
            line = count === 0 ? 'לא יירשמו הכנסות עבר. '
                : count === 1 ? 'תירשם עכשיו הכנסה אחת. '
                : 'יירשמו עכשיו ' + count + ' הכנסות, עד ' + showDate(last.last) + '. ';
        }
        text.textContent = line + (last.count ? 'הבאה' : 'הראשונה') + ' תירשם לבד ב־' + showDate(last.next) + '.';
        skipRow.hidden = !last.existing;
        skipText.textContent = last.existing === 1
            ? 'לדלג על מועד אחד שכבר רשומה בו הכנסה'
            : 'לדלג על ' + last.existing + ' מועדים שכבר רשומה בהם הכנסה';
    }

    function refresh() {
        var fixed = Boolean(form.elements.frequency.value);
        document.getElementById('income-date-label').textContent = fixed ? 'מתאריך (אפשר גם בעבר)' : 'תאריך';
        document.getElementById('income-notes-label').textContent = fixed ? 'שם (למשל: משכורת)' : 'הערות';
        var id = ++request;
        last = null;
        box.hidden = true;
        if (!fixed || !form.elements.date.value) return;
        var query = new URLSearchParams({
            start: form.elements.date.value,
            frequency: form.elements.frequency.value,
            category_id: form.elements.category_id.value,
            user_id: form.elements.user_id.value,
        });
        fetch('/api/recurrences/income-preview?' + query, { credentials: 'same-origin' })
            .then(function (r) { return r.ok ? r.json() : null; })
            .then(function (data) {
                if (id !== request || !data) return;
                last = data;
                box.hidden = false;
                render();
            })
            .catch(function () { /* the preview is a courtesy; saving works without it */ });
    }

    ['date', 'frequency', 'category_id', 'user_id'].forEach(function (name) {
        form.elements[name].addEventListener('change', refresh);
    });
    skip.addEventListener('change', render);
    form.addEventListener('submit', function () {
        form.querySelector('button[type="submit"]').disabled = true;
    });
    window.addEventListener('pageshow', function () {
        form.querySelector('button[type="submit"]').disabled = false;
        refresh();
    });

    var list = document.getElementById('fixed-incomes');
    if (!list) return;
    list.addEventListener('click', function (e) {
        var button = e.target.closest('[data-raise]');
        if (!button) return;
        var raise = document.getElementById('raise-' + button.getAttribute('data-raise'));
        raise.hidden = !raise.hidden;
        button.setAttribute('aria-expanded', String(!raise.hidden));
        if (!raise.hidden) raise.elements.amount.focus();
    });
    list.addEventListener('submit', function (e) {
        var message = e.target.getAttribute('data-confirm');
        if (message && !window.confirm(message)) e.preventDefault();
    });
})();
