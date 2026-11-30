function init_user_selection(id, num_hints) {
    $(function() {
        const input = document.getElementById(id);
        if (!input) {
            return;
        }
        new Autocomplete(input, {
            source: (query) => {
                const url = new URL(input.dataset.hintsUrl, window.location.origin);
                url.searchParams.set("substr", query);
                return fetch(url).then((response) => response.json());
            },
            items: num_hints,
            minLength: 2,
        });
    });
}
