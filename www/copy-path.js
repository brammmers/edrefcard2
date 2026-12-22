// "Copy the path" next to the folder of the bindings (templates/_copy_path.html).
(function () {
    if (!navigator.clipboard || !/Windows/.test(navigator.userAgent)) return;
    document.querySelectorAll('.copy-path').forEach(function (block) {
        const button = block.querySelector('button');
        const hint = block.querySelector('.copy-path-hint');
        const label = button.textContent;
        let timer;
        block.hidden = false;
        button.addEventListener('click', function () {
            navigator.clipboard.writeText(button.dataset.copy).then(function () {
                button.textContent = button.dataset.done;
                hint.textContent = hint.dataset.hint;
                clearTimeout(timer);
                timer = setTimeout(function () { button.textContent = label; }, 2500);
            }).catch(function () { block.hidden = true; });
        });
    });
})();
