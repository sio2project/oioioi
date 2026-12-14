function init_search_selection(id) {
    $(function() {
        const input = document.getElementById(id);
        if (!input) {
            return;
        }

        new Autocomplete(input, {
            source: (query) => Autocomplete.fetchHints(input.dataset.hintsUrl, {q: query}),
            minLength: 2,
            fitToElement: true,
            autoSelect: false,
            itemLink: (item) => item.url,
            onSelect: (item) => item.search_name || item.name,
        });
    });
}
