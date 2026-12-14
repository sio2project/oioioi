function init_user_selection(id, num_hints) {
    $(function() {
        const input = document.getElementById(id);
        if (!input) {
            return;
        }
        new Autocomplete(input, {
            source: (query) => Autocomplete.fetchHints(input.dataset.hintsUrl, {substr: query}),
            items: num_hints,
            minLength: 2,
        });
    });
}
