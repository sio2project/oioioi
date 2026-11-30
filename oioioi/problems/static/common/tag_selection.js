function add_search_tag(parent_node, key, value, text) {
    const node = $('.search-tag-root').first().clone(true);
    node.find('.badge')
        .removeClass('tag-label-')
        .addClass('tag-label-' + key);
    node.find('input')
        .prop('disabled', false)
        .prop('readonly', true)
        .prop('name', key)
        .val(value);
    node.find('.search-tag-text')
        .text(text || value);
    node.appendTo(parent_node).show();

    return node;
}

function fetch_hints(baseUrl, params) {
    const url = new URL(baseUrl, window.location.origin);
    Object.entries(params).forEach(([key, value]) => {
        url.searchParams.set(key, value);
    });
    return fetch(url).then((response) => response.json());
}

function make_source_function(
    result, autocomplete, source_default, input, hintsUrl, category = ''
) {
    return function(query) {
        if (!query.startsWith(result)) {
            autocomplete.autoSelect = false;
            autocomplete.setSource(source_default);
            return source_default(query);
        }
        return fetch_hints(input.dataset[hintsUrl], {category: category, q: query});
    };
}

function enable_autoselect_and_reload_menu(
    autocomplete, source_function, input, result
) {
    // Temporarily enable autoselect, since we will be reloading
    // the menu and want it to stay selected.
    autocomplete.autoSelect = true;
    // Reload menu immediately with source for this category.
    autocomplete.setSource(source_function);
    input.value = result;
    autocomplete.lookup();
}

function init_search_selection(id) {
    $(function() {
        const input = document.getElementById(id);
        if (!input) {
            return;
        }

        // The default source - returns hints for all tags and problems.
        const source_default = function(query) {
            return fetch_hints(input.dataset.hintsUrl, {q: query});
        };

        const autocomplete = new Autocomplete(input, {
            source: source_default,
            minLength: 2,
            fitToElement: true,
            autoSelect: false,
            onSelect: function(item) {
                // We also need to return a string to be put in the search box.
                // Sometimes we will be forcing the search menu to reload
                // immediately instead of just accepting a value - this can be
                // done by calling the autocomplete.lookup() method.
                // In such case the input box value has to be updated manually.
                let result = item.search_name || item.name;

                if (item.trigger === "origintag-menu") {
                    // When the search only matches one origintag, the hints url
                    // will return its categories too. This trigger is to help a
                    // user choose to match a particular tag only. Reloading the
                    // menu immediately will show the categories.
                    const source_origintag = make_source_function(
                        result,
                        autocomplete,
                        source_default,
                        input,
                        "selectedOriginTagHintsUrl"
                    );
                    enable_autoselect_and_reload_menu(
                        autocomplete, source_origintag, input, result
                    );
                } else if (item.trigger === "category-menu") {
                    // This trigger is to change the hints source to a specific
                    // tag's specific category's values instead of everything.
                    const source_origincategory = make_source_function(
                        result,
                        autocomplete,
                        source_default,
                        input,
                        "origininfocategoryHintsUrl",
                        item.value
                    );
                    enable_autoselect_and_reload_menu(
                        autocomplete, source_origincategory, input, result
                    );
                } else if (item.trigger !== 'problem') {
                    // At this point for anything other than a problem we
                    // want to create a search tag
                    const value = item.value;

                    // Only create new search tag if it doesn't exist yet
                    const tag = $("input[name='" + item.prefix + "'][value='" + value + "']");
                    if (tag.length === 0) {
                        const tag = value.split('_')[0];

                        // Make sure OriginInfo is after its OriginTag
                        let parent_node = $('#tag-row');
                        if (item.trigger && item.trigger.startsWith('origin')) {
                            let group_node = $('#origintag-group-' + tag);
                            if (group_node.length === 0) {
                                group_node = $(
                                    '<div>',
                                    {
                                        'id': 'origintag-group-' + tag,
                                        'class': 'origintag-group',
                                    }
                                ).appendTo(parent_node);

                                add_search_tag(group_node, 'origin', tag)
                                    .click(function() {
                                        group_node.remove();
                                    });
                            }
                            parent_node = group_node;
                        }

                        // OriginTag node already has a trigger
                        if (item.trigger !== 'origintag') {
                            let text = value;
                            if (item.trigger === 'origininfo') {
                                text = value.split('_')[1];
                            } else if (item.trigger === 'difficulty') {
                                text = item.name;
                            }

                            const node = add_search_tag(
                                parent_node, item.prefix, value, text
                            );
                            node.find('.search-tag-remove').click(function() {
                                node.remove();
                            });
                        }
                    }
                    // Reset source and autocomplete
                    autocomplete.autoSelect = false;
                    autocomplete.setSource(source_default);
                    result = "";
                } else if (item.url) {
                    window.location.href = item.url;
                }

                return result;
            },
        });
    });
}
