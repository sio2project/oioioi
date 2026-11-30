function init_search_selection(id) {
    $(function() {
        const input = document.getElementById(id);
        if (!input) {
            return;
        }

        new Autocomplete(input, {
            source: (query) => {
                const url = new URL(input.dataset.hintsUrl, window.location.origin);
                url.searchParams.set("q", query);
                return fetch(url).then((response) => response.json());
            },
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
