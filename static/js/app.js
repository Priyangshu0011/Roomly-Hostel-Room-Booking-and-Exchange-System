document.addEventListener('DOMContentLoaded', () => {
    const csrfTokenUrl = document.querySelector('meta[name="csrf-token-url"]')?.content;

    document.addEventListener('submit', (event) => {
        const form = event.target;
        if (!(form instanceof HTMLFormElement) || form.method !== 'post') return;
        const csrfInput = form.querySelector('input[name="csrfmiddlewaretoken"]');
        if (!csrfInput || new URL(form.action, window.location.href).origin !== window.location.origin) return;

        if (form.dataset.csrfRefresh === 'ready') {
            delete form.dataset.csrfRefresh;
            return;
        }

        event.preventDefault();
        if (form.dataset.csrfRefresh === 'pending') return;

        const submitter = event.submitter;
        const showError = () => {
            let error = form.querySelector('[data-csrf-refresh-error]');
            if (!error) {
                error = document.createElement('p');
                error.className = 'form-errors';
                error.setAttribute('role', 'alert');
                error.dataset.csrfRefreshError = '';
                form.prepend(error);
            }
            error.textContent = 'Could not verify this form securely. Please reload the page and try again.';
        };
        if (!csrfTokenUrl) {
            showError();
            return;
        }

        form.dataset.csrfRefresh = 'pending';
        fetch(csrfTokenUrl, {
            credentials: 'same-origin',
            cache: 'no-store',
            headers: { Accept: 'application/json' },
        })
            .then((response) => {
                if (!response.ok) throw new Error(`CSRF refresh failed with status ${response.status}`);
                return response.json();
            })
            .then((data) => {
                if (typeof data.csrfToken !== 'string') throw new Error('CSRF refresh returned no token');
                csrfInput.value = data.csrfToken;
                const error = form.querySelector('[data-csrf-refresh-error]');
                if (error) error.remove();
                form.dataset.csrfRefresh = 'ready';
                if (submitter && submitter.form === form) {
                    form.requestSubmit(submitter);
                } else {
                    form.requestSubmit();
                }
            })
            .catch((error) => {
                delete form.dataset.csrfRefresh;
                showError();
                console.error('Unable to refresh the CSRF token before form submission.', error);
            });
    }, true);

    const navToggle = document.querySelector('.nav-toggle');
    const nav = document.getElementById('primary-nav');

    if (navToggle && nav) {
        navToggle.addEventListener('click', () => {
            const expanded = navToggle.getAttribute('aria-expanded') === 'true';
            navToggle.setAttribute('aria-expanded', String(!expanded));
            nav.classList.toggle('is-open', !expanded);
        });
    }

    document.querySelectorAll('.alert-close').forEach((button) => {
        button.addEventListener('click', () => button.closest('.alert').remove());
    });

    document.querySelectorAll('[data-room-request-form]').forEach((form) => {
        const roomSelect = form.querySelector('[data-room-availability-filter]');
        if (!(roomSelect instanceof HTMLSelectElement)) return;

        const updateRoomOptions = () => {
            const selectedWorkflow = form.querySelector('input[name="request_type"]:checked')?.value;
            const hideFullRooms = selectedWorkflow !== 'EXCHANGE';

            Array.from(roomSelect.options).forEach((option) => {
                const occupancy = Number(option.dataset.occupancy);
                const capacity = Number(option.dataset.capacity);
                const full = Number.isFinite(occupancy)
                    && Number.isFinite(capacity)
                    && occupancy >= capacity;
                option.hidden = hideFullRooms && full;
                if (option.hidden) option.selected = false;
            });
        };

        form.querySelectorAll('input[name="request_type"]').forEach((input) => {
            input.addEventListener('change', updateRoomOptions);
        });
        updateRoomOptions();
    });

    document.querySelectorAll('[data-password-toggle]').forEach((button) => {
        button.addEventListener('click', () => {
            const input = document.getElementById(button.getAttribute('aria-controls'));
            if (!input) return;
            const showing = input.type === 'text';
            input.type = showing ? 'password' : 'text';
            button.textContent = showing ? 'Show' : 'Hide';
            button.setAttribute('aria-pressed', String(!showing));
        });
    });

    const countdowns = document.querySelectorAll('[data-countdown]');
    const updateCountdowns = () => {
        countdowns.forEach((element) => {
            const remainingSeconds = Math.max(
                0,
                Math.floor((Date.parse(element.dataset.countdown) - Date.now()) / 1000),
            );
            if (remainingSeconds === 0) {
                element.textContent = 'Expired';
                return;
            }
            const days = Math.floor(remainingSeconds / 86400);
            const hours = Math.floor((remainingSeconds % 86400) / 3600);
            const minutes = Math.floor((remainingSeconds % 3600) / 60);
            const duration = days ? `${days}d ${hours}h` : `${hours}h ${minutes}m`;
            element.textContent = `Expires in ${duration}`;
        });
    };
    if (countdowns.length) {
        updateCountdowns();
        window.setInterval(updateCountdowns, 30000);
    }
});
