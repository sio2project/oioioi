export class Autocomplete {
    constructor(input, config) {
        
    }

    setSource(fn) {

    }

    lookup() {

    }
}

window.Autocomplete = Autocomplete

// const ac = new Autocomplete(input, {
//   source: (query) => Promise<items>,   // fetch(hintsUrl + ?q=...)
//   minLength: 2, items: 10,
//   render: (item) => string | Node,     // default: item.name or the string itself
//   onSelect: (item) => string | void,   // returns the new input value (typeahead's `updater`)
//   autoSelect: false,
// });
// ac.setSource(fn); ac.lookup();         // needed by tag_selection.js