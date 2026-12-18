export class Autocomplete {
    constructor(input, options = {}) {
        this.input = input && input.jquery ? input[0] : input;
        this.source = options.source;
        this.minLength = options.minLength ?? 2;
        this.maxItems = options.items ?? 10;
        this.renderItem = options.render || ((item, query) => this._highlightText(this._itemText(item), query));
        this.itemLink = options.itemLink || null;
        this.onSelect = options.onSelect || null;
        this.autoSelect = Boolean(options.autoSelect);
        this.fitToElement = Boolean(options.fitToElement);
        // Name of the item field used to group hints under headers; grouping is off by default.
        this.separator = options.separator || null;

        this.items = [];
        this.activeIndex = -1;
        this.shown = false;
        this._requestId = 0;

        this.menu = document.createElement("ul");
        this.menu.className = "dropdown-menu";
        this.menu.id = `autocomplete-menu-${++Autocomplete._instanceCount}`;
        this.menu.setAttribute("role", "listbox");

        this.input.setAttribute("autocomplete", "off");
        this.input.setAttribute("role", "combobox");
        this.input.setAttribute("aria-autocomplete", "list");
        this.input.setAttribute("aria-controls", this.menu.id);
        this.input.setAttribute("aria-expanded", "false");

        this._onInput = () => this.lookup();
        this._onKeyDown = (e) => this._handleKeyDown(e);
        this._onWindowKeyDown = (e) => this._handleWindowKeyDown(e);
        this._onBlur = () => this.hide();
        this._onMenuMouseDown = (e) => {
            // Prevent the input from blurring before the click event fires.
            e.preventDefault();
        };

        this.input.addEventListener("input", this._onInput);
        this.input.addEventListener("keydown", this._onKeyDown);
        this.input.addEventListener("blur", this._onBlur);
        this.menu.addEventListener("mousedown", this._onMenuMouseDown);
    }

    /**
     * Fetches JSON hints from ``baseUrl`` with ``params`` as the query string.
     * Sends ``X-Requested-With`` like jQuery did, so that ``is_ajax()`` works on the server,
     * and rejects on non-2xx responses.
     */
    static fetchHints(baseUrl, params = {}) {
        const url = new URL(baseUrl, window.location.origin);
        Object.entries(params).forEach(([key, value]) => {
            url.searchParams.set(key, value);
        });
        return fetch(url, {headers: {"X-Requested-With": "XMLHttpRequest"}}).then((response) => {
            if (!response.ok) {
                throw new Error(`Hints request failed with status ${response.status}`);
            }
            return response.json();
        });
    }

    setSource(fn) {
        this.source = fn;
    }

    async lookup() {
        const query = this.input.value;
        if (query.length < this.minLength) {
            this.hide();
            return;
        }

        const requestId = ++this._requestId;
        let results;
        try {
            results = await this.source(query);
        } catch {
            if (requestId === this._requestId) {
                this.hide();
            }
            return;
        }

        if (requestId !== this._requestId) {
            return;
        }

        if (!Array.isArray(results) || results.length === 0) {
            this.hide();
            return;
        }

        this._render(results, query);
    }

    show() {
        if (!this.menu.isConnected) {
            this.input.insertAdjacentElement("afterend", this.menu);
        }
        this._positionMenu();
        this.menu.classList.add("show");
        this.shown = true;
        // Capture Escape on window so we run before Bootstrap's document-level capture listener
        // and don't close a parent dropdown (e.g. the navbar user menu).
        window.addEventListener("keydown", this._onWindowKeyDown, true);
        this.input.setAttribute("aria-expanded", "true");
    }

    hide() {
        // Invalidate pending requests, so that a late response doesn't reopen the menu.
        this._requestId++;
        window.removeEventListener("keydown", this._onWindowKeyDown, true);
        this.menu.classList.remove("show");
        this.menu.remove();
        this.shown = false;
        this.activeIndex = -1;
        this.items = [];
        this.input.setAttribute("aria-expanded", "false");
        this.input.removeAttribute("aria-activedescendant");
    }

    select(item) {
        this.hide();
        if (this.onSelect) {
            const nextValue = this.onSelect(item);
            if (typeof nextValue === "string") {
                this.input.value = nextValue;
            }
        } else {
            this.input.value = this._itemText(item);
        }
        const href = this._itemLink(item);
        if (href) {
            window.location.href = href;
        }
    }

    destroy() {
        this.hide();
        this.input.removeEventListener("input", this._onInput);
        this.input.removeEventListener("keydown", this._onKeyDown);
        this.input.removeEventListener("blur", this._onBlur);
        this.menu.removeEventListener("mousedown", this._onMenuMouseDown);
        this.menu.remove();
    }

    _itemText(item) {
        if (typeof item === "string") {
            return item;
        }
        return item && typeof item.name === "string" ? item.name : String(item ?? "");
    }

    _highlightText(text, query) {
        if (!query) {
            return text;
        }
        const escaped = query.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
        const parts = text.split(new RegExp(`(${escaped})`, "gi"));
        if (parts.length === 1) {
            return text;
        }
        const fragment = document.createDocumentFragment();
        parts.forEach((part, index) => {
            if (!part) {
                return;
            }
            if (index % 2 === 1) {
                const strong = document.createElement("strong");
                strong.textContent = part;
                fragment.appendChild(strong);
            } else {
                fragment.appendChild(document.createTextNode(part));
            }
        });
        return fragment;
    }

    _itemCategory(item) {
        if (!this.separator || !item || typeof item !== "object") {
            return null;
        }
        const category = item[this.separator];
        return typeof category === "string" && category.length > 0 ? category : null;
    }

    _itemLink(item) {
        if (typeof this.itemLink !== "function") {
            return null;
        }
        const href = this.itemLink(item);
        return typeof href === "string" && href.length > 0 ? href : null;
    }

    _positionMenu() {
        const style = window.getComputedStyle(this.input);
        const marginTop = parseFloat(style.marginTop) || 0;
        const marginLeft = parseFloat(style.marginLeft) || 0;
        this.menu.style.top = `${this.input.offsetTop - marginTop + this.input.offsetHeight}px`;
        this.menu.style.left = `${this.input.offsetLeft - marginLeft}px`;
        if (this.fitToElement) {
            this.menu.style.minWidth = `${this.input.offsetWidth}px`;
        }
    }

    _render(results, query) {
        const sliced = this.maxItems > 0 ? results.slice(0, this.maxItems) : results;
        this.items = sliced;
        this.menu.replaceChildren();

        let prevCategory = null;
        sliced.forEach((item, index) => {
            const category = this._itemCategory(item);
            if (index > 0 && category !== prevCategory) {
                const dividerLi = document.createElement("li");
                dividerLi.setAttribute("role", "presentation");
                const divider = document.createElement("hr");
                divider.className = "dropdown-divider";
                dividerLi.appendChild(divider);
                this.menu.appendChild(dividerLi);
            }
            if (category !== null && (index === 0 || category !== prevCategory)) {
                const headerLi = document.createElement("li");
                headerLi.setAttribute("role", "presentation");
                const header = document.createElement("h6");
                header.className = "dropdown-header";
                header.textContent = category;
                headerLi.appendChild(header);
                this.menu.appendChild(headerLi);
            }
            prevCategory = category;

            const li = document.createElement("li");
            li.setAttribute("role", "presentation");
            const href = this._itemLink(item);
            const option = href ? document.createElement("a") : document.createElement("button");
            if (href) {
                option.href = href;
            } else {
                option.type = "button";
            }
            option.id = `${this.menu.id}-option-${index}`;
            option.className = "dropdown-item";
            option.tabIndex = -1;
            option.setAttribute("role", "option");

            const rendered = this.renderItem(item, query);
            if (rendered instanceof Node) {
                option.appendChild(rendered);
            } else {
                option.textContent = String(rendered ?? "");
            }

            option.addEventListener("mouseenter", () => this._setActive(index));
            option.addEventListener("click", (e) => {
                // Let modified or non-primary clicks on links open in a new tab/window natively.
                if (href && (e.ctrlKey || e.metaKey || e.shiftKey || e.altKey || e.button !== 0)) {
                    return;
                }
                if (href) {
                    e.preventDefault();
                }
                this.select(item);
            });

            li.appendChild(option);
            this.menu.appendChild(li);
        });

        this._setActive(this.autoSelect ? 0 : -1);
        this.show();
    }

    _setActive(index) {
        this.activeIndex = index;
        const options = this.menu.querySelectorAll(".dropdown-item");
        options.forEach((opt, i) => {
            const isActive = i === index;
            opt.classList.toggle("active", isActive);
            opt.setAttribute("aria-selected", isActive ? "true" : "false");
            if (isActive) {
                this.input.setAttribute("aria-activedescendant", opt.id);
            }
        });
        if (index < 0 || index >= options.length) {
            this.input.removeAttribute("aria-activedescendant");
        }
    }

    _handleWindowKeyDown(e) {
        if (!this.shown || this.items.length === 0) {
            return;
        }
        if (e.key === "Escape" && e.target === this.input) {
            e.preventDefault();
            e.stopPropagation();
            this.hide();
        }
    }

    _handleKeyDown(e) {
        if (!this.shown || this.items.length === 0) {
            return;
        }

        if (e.key === "ArrowDown") {
            e.preventDefault();
            const next = (this.activeIndex + 1) % this.items.length;
            this._setActive(next);
        } else if (e.key === "ArrowUp") {
            e.preventDefault();
            const prev = this.activeIndex <= 0 ? this.items.length - 1 : this.activeIndex - 1;
            this._setActive(prev);
        } else if (e.key === "Enter") {
            if (this.activeIndex >= 0 && this.activeIndex < this.items.length) {
                e.preventDefault();
                this.select(this.items[this.activeIndex]);
            } else {
                this.hide();
            }
        } else if (e.key === "Escape") {
            e.preventDefault();
            // Don't let Bootstrap also close a dropdown that contains the input (e.g. the navbar user menu).
            e.stopPropagation();
            this.hide();
        }
    }
}

Autocomplete._instanceCount = 0;

window.Autocomplete = Autocomplete;
