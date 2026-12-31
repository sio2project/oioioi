function getAllPiIds() {
    const piFields = $('#id_problem_instance_id option');
    let piIds = piFields.map(function() { return $(this).val(); }).get();
    piIds = piIds.filter(i => i !== "");
    return piIds;
}

/**
 * Guesses the problem instance from the solution's file name, e.g. "abc.cpp"
 * gives the problem with short name "abc". Returns null when no problem or
 * more than one problem matches.
 * Keep in sync with parse_problem in
 * ProgrammingProblemController.adjust_submission_form, which does the same
 * for files dropped on the page.
 */
function guessProblemInstanceId(filename) {
    const parts = filename.split('.');
    if (parts.length !== 2)
        return null;
    const problem = parts[0];

    let problemInstanceId = null;
    for (const option of $('#id_problem_instance_id option')) {
        if (option.value === '' || !option.text.includes(problem))
            continue;
        // A second match makes the file name ambiguous, so select nothing
        // (same as parse_problem on the server).
        if (problemInstanceId !== null)
            return null;
        problemInstanceId = option.value;
    }
    return problemInstanceId;
}

/**
 * Works in submit view in order to update program languages picker and code
 * field based on the user input to code and file fields.
 */
$(function() {
    const piIds = getAllPiIds();
    const fileField = $('#id_file');
    const codeField = $('#id_code');
    const progLangs = new Map(Array.from(piIds, x => [x, '#id_prog_lang_' + x]));
    const languageFields = $(Array.from(progLangs.values()).join());
    // Initial values hold the user's preferred language, restored when the file is cleared.
    const initialLangs = new Map(Array.from(progLangs, ([piId, progLang]) => [piId, $(progLang).val()]));
    let hadFile = false;

    // Selects the problem matching the chosen file's name, unless the user has
    // already chosen a problem.
    function selectProblemFromFile() {
        const problemField = $('#id_problem_instance_id');
        const file = fileField[0].files[0];
        if (!file || !problemField.length || problemField.val())
            return;

        const problemInstanceId = guessProblemInstanceId(file.name);
        if (problemInstanceId !== null)
            problemField.val(problemInstanceId).trigger('change');
    }

    function userInput() {
        const fileFieldVal = fileField.val();

        if (fileFieldVal)
            codeField.prop('disabled', true);
        else
            codeField.prop('disabled', false);

        if (fileFieldVal || !codeField.val())
            languageFields.prop('disabled', true);
        else
            languageFields.prop('disabled', false);

        if (fileFieldVal) {
            const hints_url = fileField.data("languagehintsurl");
            const dict = {pi_ids: piIds, filename: fileFieldVal, problemsite_key: window.problemsiteKey};
            $.getJSON(hints_url, dict, function(data) {
                progLangs.forEach(function(progLang, piId) {
                    $(progLang).val(data[piId] ?? '');
                });
            });
        } else if (hadFile) {
            progLangs.forEach(function(progLang, piId) {
                $(progLang).val(initialLangs.get(piId));
            });
        }
        hadFile = Boolean(fileFieldVal);
    }

    fileField.on('input', selectProblemFromFile);

    if(fileField.length && codeField.length && languageFields.length) {
        codeField.on('input', userInput);
        fileField.on('input', userInput);
        userInput();
    }
});