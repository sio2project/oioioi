$(document).ready(function() {
    const origintag = $("#filters").data("origintag");

    const search_tag = $(".search-tag");
    const checkbox_menu_toggle = $(".checkbox-menu-toggle");
    const checkbox_menu = $(".checkbox-menu");

    // Clicking a tag toggles whether its option is included in the filters.
    search_tag.on("click", function() {
        var value = $(this).find(".search-tag-text").text();
        var category = $(this).closest(".search-tags").prop("id");
        category = category.slice(0, category.length - "-search-tags".length);
        $("#" + category + "-filters")
            .find("input[type='checkbox']").filter("[value='" + value + "']")
            .click();
    });

    // Reimplement toggle to stop menu from closing on click
    checkbox_menu_toggle.on("click", function(e) {
        if ($(e.target).is(this)) {
            var target = $($(this).attr("data-bs-target"));
            if ($(this).hasClass("collapsed")) {
                checkbox_menu_toggle.addClass("collapsed");
                checkbox_menu.removeClass("show");
                $(this).removeClass("collapsed");
                target.addClass("show");
            } else {
                $(this).addClass("collapsed");
                target.removeClass("show");
            }
        }
    });

    checkbox_menu.on("change", "input[type='checkbox']", function() {
        $(this).closest("li").toggleClass("active", this.checked);

        var value = origintag + "_" + $(this).val();
        var label = $("input[value='" + value + "']").parent().parent();
        label.toggleClass("search-tag-inactive", !this.checked);
        label.find("input")
             .prop("disabled", !this.checked)
             .prop("readonly", this.checked);
    });

    // A category with all of its options selected does not filter anything,
    // so leave it out of the submitted query. Otherwise problems without a
    // value in that category would be excluded.
    function fullySelectedCategories() {
        return checkbox_menu.filter(function() {
            const boxes = $(this).find("input[type='checkbox']");
            return boxes.length > 0 && boxes.not(":checked").length === 0;
        }).find("input[type='checkbox']").first().map(function() {
            return this.name;
        }).get();
    }

    const filters_form = document.getElementById("task-archive-filters");
    if (filters_form) {
        filters_form.addEventListener("formdata", function(e) {
            fullySelectedCategories().forEach(function(category) {
                e.formData.delete(category);
            });
        });
    }

    const search_form = document.getElementById("problemset-search");
    if (search_form) {
        search_form.addEventListener("formdata", function(e) {
            const skipped = new Set();
            fullySelectedCategories().forEach(function(category) {
                $("#" + category + "-filters input[type='checkbox']").each(function() {
                    skipped.add(origintag + "_" + this.value);
                });
            });
            const origins = e.formData.getAll("origin");
            e.formData.delete("origin");
            origins.forEach(function(origin) {
                if (!skipped.has(origin)) {
                    e.formData.append("origin", origin);
                }
            });
        });
    }

    // Disable bootstrap collapse transition as it is glitched with filter buttons
    $.fn.collapse.Constructor.TRANSITION_DURATION = 0;
});
