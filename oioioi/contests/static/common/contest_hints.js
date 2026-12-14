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
            onSelect: (item) => {
                const result = item.search_name || item.name;
                if (item.url) {
                    window.location.href = item.url;
                }
                return result;
            },
        });
    });
}
